import re
from io import BytesIO
from typing import Any

from docx import Document as DocxDocument
from pypdf import PdfReader

from shared.schemas import (
    DocumentSource,
    ExtractionMethod,
    FileType,
    NormalizedDocument,
    TableData,
)


def _extract_tables_from_text(text: str, page_num: int) -> list[TableData]:
    """Heuristic table detector for pipe-delimited or multi-space tabular rows."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tables: list[TableData] = []
    block: list[list[str]] = []

    def flush_block() -> None:
        nonlocal block
        if len(block) >= 2:
            tables.append(TableData(page=page_num, headers=block[0], rows=block[1:]))
        block = []

    for line in lines:
        if "|" in line and line.count("|") >= 2:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not all(set(c) <= {"-", ":"} for c in cells if c):
                block.append(cells)
        elif re.search(r"\s{3,}", line):
            cells = [c.strip() for c in re.split(r"\s{3,}", line) if c.strip()]
            if len(cells) >= 3:
                block.append(cells)
            else:
                flush_block()
        else:
            flush_block()
    flush_block()
    return tables


def _extract_key_values(text: str) -> dict[str, str]:
    kv: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if ":" in line and len(line) < 160:
            key, val = line.split(":", 1)
            key = key.strip()
            val = val.strip()
            if 2 <= len(key) <= 40 and val and not key.startswith("http"):
                kv[key] = val
    return kv


def extract_pdf_native(
    document_id: str,
    bucket: str,
    key: str,
    data: bytes,
    content_hash: str,
) -> NormalizedDocument:
    reader = PdfReader(BytesIO(data))
    pages_text: list[str] = []
    tables: list[TableData] = []

    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages_text.append(txt)
            tables.extend(_extract_tables_from_text(txt, idx))

    full_text = "\n\n".join(pages_text)
    raw_meta = reader.metadata or {}
    metadata: dict[str, Any] = {
        "title": str(raw_meta.get("/Title", "") or ""),
        "author": str(raw_meta.get("/Author", "") or ""),
        "subject": str(raw_meta.get("/Subject", "") or ""),
        "creator": str(raw_meta.get("/Creator", "") or ""),
        "parser": "pypdf",
    }
    return NormalizedDocument(
        document_id=document_id,
        source_uri=f"s3://{bucket}/{key}",
        source=DocumentSource(bucket=bucket, key=key),
        file_type=FileType.PDF,
        extraction_method=ExtractionMethod.NATIVE,
        text=full_text,
        tables=tables,
        key_values=_extract_key_values(full_text),
        metadata=metadata,
        content_hash=content_hash,
        page_count=len(reader.pages),
    )


def extract_docx_native(
    document_id: str,
    bucket: str,
    key: str,
    data: bytes,
    content_hash: str,
) -> NormalizedDocument:
    doc = DocxDocument(BytesIO(data))
    paragraphs: list[str] = []
    headings: list[str] = []

    for p in doc.paragraphs:
        txt = p.text.strip()
        if not txt:
            continue
        style_name = (p.style.name or "").lower() if p.style else ""
        if "heading" in style_name or "title" in style_name:
            headings.append(txt)
        paragraphs.append(txt)

    tables: list[TableData] = []
    table_lines: list[str] = []
    key_values: dict[str, str] = {}
    for table in doc.tables:
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if not rows:
            continue
        headers = rows[0]
        body_rows = rows[1:]
        tables.append(TableData(page=1, headers=headers, rows=body_rows))
        if len(headers) == 2:
            for r in rows:
                if len(r) == 2 and r[0] and r[1]:
                    key_values[r[0].rstrip(":")] = r[1]
                    table_lines.append(f"{r[0].rstrip(':')}: {r[1]}")
        else:
            for r in rows:
                table_lines.append(" | ".join(r))

    full_text = "\n".join(paragraphs + table_lines)
    for k, v in _extract_key_values(full_text).items():
        key_values.setdefault(k, v)

    props = doc.core_properties
    metadata: dict[str, Any] = {
        "title": props.title or "",
        "author": props.author or "",
        "subject": props.subject or "",
        "headings": headings,
        "parser": "python-docx",
    }
    return NormalizedDocument(
        document_id=document_id,
        source_uri=f"s3://{bucket}/{key}",
        source=DocumentSource(bucket=bucket, key=key),
        file_type=FileType.DOCX,
        extraction_method=ExtractionMethod.NATIVE,
        text=full_text,
        tables=tables,
        key_values=key_values,
        metadata=metadata,
        content_hash=content_hash,
        page_count=1,
    )
