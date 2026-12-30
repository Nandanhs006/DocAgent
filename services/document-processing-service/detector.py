from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

from shared.schemas import ExtractionMethod, FileType


def detect_file_type(filename: str) -> FileType:
    ext = Path(filename).suffix.lower().lstrip(".")
    mapping = {
        "pdf": FileType.PDF,
        "docx": FileType.DOCX,
        "png": FileType.PNG,
        "jpg": FileType.JPG,
        "jpeg": FileType.JPEG,
    }
    if ext not in mapping:
        raise ValueError(f"Unsupported file extension: .{ext}")
    return mapping[ext]


def is_scanned_pdf(data: bytes, min_chars_per_page: int = 40) -> tuple[bool, dict]:
    """
    Distinguish scanned (image-only) PDFs from digitally generated text PDFs.
    Returns (is_scanned, diagnostics).
    """
    reader = PdfReader(BytesIO(data))
    page_count = len(reader.pages)
    if page_count == 0:
        return True, {"page_count": 0, "total_chars": 0, "avg_chars_per_page": 0.0, "image_pages": 0}

    total_chars = 0
    image_pages = 0
    for page in reader.pages:
        text = (page.extract_text() or "").strip()
        total_chars += len(text)
        try:
            images = list(getattr(page, "images", []))
            if images:
                image_pages += 1
        except Exception:
            pass

    avg_chars = total_chars / page_count
    scanned = total_chars == 0 or (avg_chars < min_chars_per_page and image_pages >= 1) or avg_chars < 15
    return scanned, {
        "page_count": page_count,
        "total_chars": total_chars,
        "avg_chars_per_page": round(avg_chars, 2),
        "image_pages": image_pages,
    }


def select_extraction_method(
    file_type: FileType,
    data: bytes,
    min_chars_per_page: int = 40,
) -> tuple[ExtractionMethod, dict]:
    if file_type in (FileType.PNG, FileType.JPG, FileType.JPEG):
        return ExtractionMethod.TEXTRACT, {"reason": "image_input"}
    if file_type == FileType.DOCX:
        return ExtractionMethod.NATIVE, {"reason": "docx_native_parser"}

    scanned, diagnostics = is_scanned_pdf(data, min_chars_per_page=min_chars_per_page)
    if scanned:
        return ExtractionMethod.TEXTRACT, {"reason": "scanned_pdf", **diagnostics}
    return ExtractionMethod.NATIVE, {"reason": "text_pdf", **diagnostics}
