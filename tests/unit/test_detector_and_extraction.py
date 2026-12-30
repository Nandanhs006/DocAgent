from pathlib import Path

from conftest import load_svc_module

from shared.schemas import ExtractionMethod, FileType

ROOT = Path(__file__).resolve().parent.parent.parent
SAMPLES = ROOT / "documents" / "samples"


def test_text_pdf_uses_native_extraction():
    detector = load_svc_module("document-processing-service", "detector", "t_det_1")
    data = (SAMPLES / "finance_invoice_001.pdf").read_bytes()
    ft = detector.detect_file_type("finance_invoice_001.pdf")
    assert ft == FileType.PDF
    method, diag = detector.select_extraction_method(ft, data)
    assert method == ExtractionMethod.NATIVE
    assert diag["reason"] == "text_pdf"


def test_scanned_pdf_routes_to_textract():
    detector = load_svc_module("document-processing-service", "detector", "t_det_2")
    data = (SAMPLES / "finance_invoice_scan_002.pdf").read_bytes()
    ft = detector.detect_file_type("finance_invoice_scan_002.pdf")
    method, diag = detector.select_extraction_method(ft, data)
    assert method == ExtractionMethod.TEXTRACT
    assert diag["reason"] == "scanned_pdf"


def test_png_routes_to_textract():
    detector = load_svc_module("document-processing-service", "detector", "t_det_3")
    data = (SAMPLES / "finance_receipt_003.png").read_bytes()
    ft = detector.detect_file_type("finance_receipt_003.png")
    assert ft == FileType.PNG
    method, _ = detector.select_extraction_method(ft, data)
    assert method == ExtractionMethod.TEXTRACT


def test_docx_native_extraction_includes_tables_and_kv():
    native = load_svc_module("document-processing-service", "native_extractor", "t_nat_1")
    data = (SAMPLES / "hr_onboarding_form_002.docx").read_bytes()
    doc = native.extract_docx_native("doc-1", "bucket", "hr.docx", data, "hash")
    assert doc.extraction_method == ExtractionMethod.NATIVE
    assert doc.file_type == FileType.DOCX
    assert doc.key_values["Employee Name"] == "Aarav Mehta"
    assert "Aarav Mehta" in doc.text
    assert len(doc.tables) >= 1


def test_textract_block_parser_reconstructs_text_kv_and_table():
    mod = load_svc_module("document-processing-service", "textract_adapter", "t_tex_1")
    blocks = [
        {"Id": "l1", "BlockType": "LINE", "Page": 1, "Text": "Invoice Number: INV-900"},
        {"Id": "w1", "BlockType": "WORD", "Text": "Invoice"},
        {"Id": "w2", "BlockType": "WORD", "Text": "INV-900"},
        {
            "Id": "k1",
            "BlockType": "KEY_VALUE_SET",
            "EntityTypes": ["KEY"],
            "Relationships": [{"Type": "CHILD", "Ids": ["w1"]}, {"Type": "VALUE", "Ids": ["v1"]}],
        },
        {
            "Id": "v1",
            "BlockType": "KEY_VALUE_SET",
            "EntityTypes": ["VALUE"],
            "Relationships": [{"Type": "CHILD", "Ids": ["w2"]}],
        },
        {"Id": "cw1", "BlockType": "WORD", "Text": "Item"},
        {"Id": "cw2", "BlockType": "WORD", "Text": "Total"},
        {"Id": "cw3", "BlockType": "WORD", "Text": "Hosting"},
        {"Id": "cw4", "BlockType": "WORD", "Text": "5000"},
        {"Id": "c1", "BlockType": "CELL", "RowIndex": 1, "ColumnIndex": 1, "Relationships": [{"Type": "CHILD", "Ids": ["cw1"]}]},
        {"Id": "c2", "BlockType": "CELL", "RowIndex": 1, "ColumnIndex": 2, "Relationships": [{"Type": "CHILD", "Ids": ["cw2"]}]},
        {"Id": "c3", "BlockType": "CELL", "RowIndex": 2, "ColumnIndex": 1, "Relationships": [{"Type": "CHILD", "Ids": ["cw3"]}]},
        {"Id": "c4", "BlockType": "CELL", "RowIndex": 2, "ColumnIndex": 2, "Relationships": [{"Type": "CHILD", "Ids": ["cw4"]}]},
        {
            "Id": "t1",
            "BlockType": "TABLE",
            "Page": 1,
            "Relationships": [{"Type": "CHILD", "Ids": ["c1", "c2", "c3", "c4"]}],
        },
    ]
    text, tables, kv, pages = mod._parse_textract_blocks(blocks)
    assert pages == 1
    assert "INV-900" in text
    assert kv["Invoice"] == "INV-900"
    assert tables[0].headers == ["Item", "Total"]
    assert tables[0].rows == [["Hosting", "5000"]]
