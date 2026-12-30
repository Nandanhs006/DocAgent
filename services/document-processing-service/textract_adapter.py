import shutil
import time
from abc import ABC, abstractmethod
from io import BytesIO
from typing import Any

import boto3
from PIL import Image
from pypdf import PdfReader

from shared.config.settings import Settings
from shared.schemas import (
    DocumentSource,
    ExtractionMethod,
    FileType,
    NormalizedDocument,
    TableData,
)
from shared.utilities import TransientError


class TextractAdapter(ABC):
    @abstractmethod
    def analyze(
        self,
        document_id: str,
        bucket: str,
        key: str,
        file_type: FileType,
        data: bytes,
        content_hash: str,
    ) -> NormalizedDocument:
        """Run OCR/layout/forms/table extraction and normalize output."""


def _parse_textract_blocks(blocks: list[dict[str, Any]]) -> tuple[str, list[TableData], dict[str, str], int]:
    block_map = {b["Id"]: b for b in blocks if "Id" in b}

    def get_text(block: dict[str, Any]) -> str:
        words: list[str] = []
        for rel in block.get("Relationships", []):
            if rel["Type"] == "CHILD":
                for cid in rel["Ids"]:
                    child = block_map.get(cid, {})
                    ctype = child.get("BlockType")
                    if ctype == "WORD":
                        words.append(child.get("Text", ""))
                    elif ctype == "SELECTION_ELEMENT" and child.get("SelectionStatus") == "SELECTED":
                        words.append("[X]")
        return " ".join(words).strip()

    lines: list[str] = []
    pages: set[int] = set()
    key_blocks: list[dict[str, Any]] = []
    value_map: dict[str, dict[str, Any]] = {}
    table_blocks: list[dict[str, Any]] = []

    for b in blocks:
        btype = b.get("BlockType")
        if "Page" in b:
            pages.add(int(b["Page"]))
        if btype == "LINE" and b.get("Text"):
            lines.append(b["Text"])
        elif btype == "KEY_VALUE_SET":
            entity_types = b.get("EntityTypes", [])
            if "KEY" in entity_types:
                key_blocks.append(b)
            else:
                value_map[b["Id"]] = b
        elif btype == "TABLE":
            table_blocks.append(b)

    key_values: dict[str, str] = {}
    for kb in key_blocks:
        key_text = get_text(kb)
        val_text = ""
        for rel in kb.get("Relationships", []):
            if rel["Type"] == "VALUE":
                for vid in rel["Ids"]:
                    if vid in value_map:
                        val_text = get_text(value_map[vid])
        if key_text and val_text:
            key_values[key_text.rstrip(":")] = val_text

    tables: list[TableData] = []
    for tb in table_blocks:
        grid: dict[tuple[int, int], str] = {}
        max_row = 0
        max_col = 0
        for rel in tb.get("Relationships", []):
            if rel["Type"] == "CHILD":
                for cid in rel["Ids"]:
                    cell = block_map.get(cid, {})
                    if cell.get("BlockType") != "CELL":
                        continue
                    r = int(cell.get("RowIndex", 1))
                    c = int(cell.get("ColumnIndex", 1))
                    grid[(r, c)] = get_text(cell)
                    max_row = max(max_row, r)
                    max_col = max(max_col, c)
        if max_row >= 1 and max_col >= 1:
            matrix = [
                [grid.get((r, c), "") for c in range(1, max_col + 1)]
                for r in range(1, max_row + 1)
            ]
            tables.append(
                TableData(
                    page=int(tb.get("Page", 1)),
                    headers=matrix[0],
                    rows=matrix[1:],
                )
            )

    return "\n".join(lines), tables, key_values, max(1, len(pages))


class AWSTextractAdapter(TextractAdapter):
    """Production Amazon Textract adapter supporting sync images and async multi-page PDFs."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        kwargs: dict[str, Any] = {"region_name": settings.aws_region}
        if settings.cloud_mode == "localstack" and settings.aws_endpoint_url:
            kwargs["endpoint_url"] = settings.aws_endpoint_url
            kwargs["aws_access_key_id"] = settings.aws_access_key_id or "test"
            kwargs["aws_secret_access_key"] = settings.aws_secret_access_key or "test"
        self.client = boto3.client("textract", **kwargs)

    def _poll_async_job(self, job_id: str, timeout_seconds: int = 120) -> list[dict[str, Any]]:
        deadline = time.monotonic() + timeout_seconds
        blocks: list[dict[str, Any]] = []
        while time.monotonic() < deadline:
            resp = self.client.get_document_analysis(JobId=job_id)
            status = resp["JobStatus"]
            if status == "SUCCEEDED":
                blocks.extend(resp.get("Blocks", []))
                next_token = resp.get("NextToken")
                while next_token:
                    page_resp = self.client.get_document_analysis(
                        JobId=job_id, NextToken=next_token
                    )
                    blocks.extend(page_resp.get("Blocks", []))
                    next_token = page_resp.get("NextToken")
                return blocks
            if status == "FAILED":
                raise RuntimeError(f"Textract job {job_id} failed: {resp.get('StatusMessage')}")
            time.sleep(2.0)
        raise TransientError(f"Textract job {job_id} timed out after {timeout_seconds}s")

    def analyze(
        self,
        document_id: str,
        bucket: str,
        key: str,
        file_type: FileType,
        data: bytes,
        content_hash: str,
    ) -> NormalizedDocument:
        try:
            if file_type == FileType.PDF:
                start_resp = self.client.start_document_analysis(
                    DocumentLocation={"S3Object": {"Bucket": bucket, "Name": key}},
                    FeatureTypes=["TABLES", "FORMS", "LAYOUT"],
                )
                blocks = self._poll_async_job(start_resp["JobId"])
            else:
                resp = self.client.analyze_document(
                    Document={"Bytes": data},
                    FeatureTypes=["TABLES", "FORMS", "LAYOUT"],
                )
                blocks = resp.get("Blocks", [])
        except TransientError:
            raise
        except Exception as exc:
            err_name = type(exc).__name__
            if any(k in err_name or k in str(exc) for k in ("Throttl", "Provisioned", "InternalServer")):
                raise TransientError(f"Transient Textract error: {exc}") from exc
            raise

        text, tables, key_values, page_count = _parse_textract_blocks(blocks)
        return NormalizedDocument(
            document_id=document_id,
            source_uri=f"s3://{bucket}/{key}",
            source=DocumentSource(bucket=bucket, key=key),
            file_type=file_type,
            extraction_method=ExtractionMethod.TEXTRACT,
            text=text,
            tables=tables,
            key_values=key_values,
            metadata={"ocr_engine": "aws_textract", "block_count": len(blocks)},
            content_hash=content_hash,
            page_count=page_count,
        )


class LocalTextractAdapter(TextractAdapter):
    """
    Local Textract adapter for offline dev/testing.
    Uses Tesseract if installed on PATH; otherwise reads OCR sidecar text embedded
    in PNG tEXt chunks or PDF Subject metadata when generated by the local sample builder.
    """

    def _extract_kv(self, text: str) -> dict[str, str]:
        kv: dict[str, str] = {}
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if ":" in line and len(line) < 160:
                k, v = line.split(":", 1)
                k, v = k.strip(), v.strip()
                if 2 <= len(k) <= 40 and v and not k.startswith("http"):
                    kv[k] = v
        return kv

    def _run_tesseract(self, image: Image.Image) -> str | None:
        if not shutil.which("tesseract"):
            return None
        try:
            import pytesseract  # type: ignore

            return pytesseract.image_to_string(image).strip()
        except Exception:
            return None

    def analyze(
        self,
        document_id: str,
        bucket: str,
        key: str,
        file_type: FileType,
        data: bytes,
        content_hash: str,
    ) -> NormalizedDocument:
        ocr_text = ""
        engine = "local_mock"
        page_count = 1
        dimensions: dict[str, int] = {}

        if file_type in (FileType.PNG, FileType.JPG, FileType.JPEG):
            img = Image.open(BytesIO(data))
            dimensions = {"width": img.width, "height": img.height}
            tess = self._run_tesseract(img)
            if tess:
                ocr_text = tess
                engine = "pytesseract"
            elif "ocr_text" in img.info:
                ocr_text = str(img.info["ocr_text"]).strip()
                engine = "local_image_ocr_layer"
            elif "Description" in img.info:
                ocr_text = str(img.info["Description"]).strip()
                engine = "local_image_ocr_layer"
        elif file_type == FileType.PDF:
            reader = PdfReader(BytesIO(data))
            page_count = max(1, len(reader.pages))
            meta = reader.metadata or {}
            # Check embedded raster images for Tesseract OCR first
            extracted_pages: list[str] = []
            if shutil.which("tesseract"):
                for page in reader.pages:
                    for image_file in getattr(page, "images", []):
                        try:
                            img = Image.open(BytesIO(image_file.data))
                            txt = self._run_tesseract(img)
                            if txt:
                                extracted_pages.append(txt)
                        except Exception:
                            continue
            if extracted_pages:
                ocr_text = "\n\n".join(extracted_pages)
                engine = "pytesseract"
            else:
                ocr_layer = str(meta.get("/Keywords", "") or "").strip()
                if ocr_layer.startswith("OCR_LAYER:"):
                    ocr_text = ocr_layer.removeprefix("OCR_LAYER:").replace("\\n", "\n").strip()
                    engine = "local_pdf_ocr_layer"
                else:
                    # Try embedded image metadata if PDF wraps a PNG/raster scan
                    for page in reader.pages:
                        for image_file in getattr(page, "images", []):
                            try:
                                img = Image.open(BytesIO(image_file.data))
                                if "ocr_text" in img.info:
                                    extracted_pages.append(str(img.info["ocr_text"]).strip())
                            except Exception:
                                continue
                    if extracted_pages:
                        ocr_text = "\n\n".join(extracted_pages)
                        engine = "local_image_ocr_layer"

        metadata: dict[str, Any] = {
            "ocr_engine": engine,
            "simulated_textract": True,
            **dimensions,
        }
        if not ocr_text:
            metadata["warning"] = (
                "No OCR text extracted in local mock mode. "
                "Install Tesseract or set TEXTRACT_MODE=aws for arbitrary scanned images."
            )

        return NormalizedDocument(
            document_id=document_id,
            source_uri=f"s3://{bucket}/{key}",
            source=DocumentSource(bucket=bucket, key=key),
            file_type=file_type,
            extraction_method=ExtractionMethod.TEXTRACT,
            text=ocr_text,
            tables=[],
            key_values=self._extract_kv(ocr_text),
            metadata=metadata,
            content_hash=content_hash,
            page_count=page_count,
        )


def build_textract_adapter(settings: Settings) -> TextractAdapter:
    if settings.textract_mode == "aws":
        return AWSTextractAdapter(settings)
    return LocalTextractAdapter()
