"""Generate realistic sample documents (text PDF, scanned PDF, DOCX, PNG) and eval dataset."""

import json
from io import BytesIO
from pathlib import Path

from docx import Document as DocxDocument
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT / "documents" / "samples"
TEST_DATA_DIR = ROOT / "documents" / "test-data"
EVAL_DATASET_DIR = ROOT / "evaluations" / "datasets"
EVAL_EXPECTED_DIR = ROOT / "evaluations" / "expected"


def _ensure_dirs() -> None:
    for d in (SAMPLES_DIR, TEST_DATA_DIR, EVAL_DATASET_DIR, EVAL_EXPECTED_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _write_text_pdf(path: Path, title: str, lines: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle(title)
    y = 750
    c.setFont("Helvetica-Bold", 15)
    c.drawString(50, y, title)
    y -= 28
    c.setFont("Helvetica", 10.5)
    for line in lines:
        if line == "---":
            y -= 8
            c.line(50, y, 560, y)
            y -= 14
            continue
        c.drawString(50, y, line)
        y -= 17
        if y < 60:
            c.showPage()
            c.setFont("Helvetica", 10.5)
            y = 750
    c.save()


def _render_scan_image(title: str, lines: list[str]) -> Image.Image:
    img = Image.new("RGB", (1240, 1600), color=(248, 246, 240))
    draw = ImageDraw.Draw(img)
    try:
        font_title = ImageFont.truetype("arial.ttf", 34)
        font_body = ImageFont.truetype("arial.ttf", 22)
    except OSError:
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()

    # Subtle border simulating a flatbed scan
    draw.rectangle([36, 36, 1204, 1564], outline=(185, 182, 174), width=3)
    draw.text((80, 90), title, fill=(25, 25, 30), font=font_title)
    y = 165
    for line in lines:
        if line == "---":
            draw.line([(80, y + 8), (1160, y + 8)], fill=(150, 150, 150), width=2)
            y += 28
            continue
        draw.text((80, y), line, fill=(40, 40, 45), font=font_body)
        y += 40
    return img


def _write_png_scan(path: Path, title: str, lines: list[str]) -> None:
    img = _render_scan_image(title, lines)
    ocr_text = "\n".join([title] + [line for line in lines if line != "---"])
    meta = PngImagePlugin.PngInfo()
    meta.add_text("ocr_text", ocr_text)
    img.save(path, format="PNG", pnginfo=meta)


def _write_scanned_pdf(path: Path, title: str, lines: list[str]) -> None:
    """Create an image-only PDF (zero extractable text layer) mimicking a scanned doc."""
    img = _render_scan_image(title, lines)
    buf = BytesIO()
    ocr_text = "\n".join([title] + [line for line in lines if line != "---"])
    meta = PngImagePlugin.PngInfo()
    meta.add_text("ocr_text", ocr_text)
    img.save(buf, format="PNG", pnginfo=meta)
    buf.seek(0)

    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle(title)
    # Local Textract adapter reads OCR_LAYER when Tesseract isn't installed locally
    c.setKeywords("OCR_LAYER:" + ocr_text.replace("\n", "\\n"))
    c.drawImage(ImageReader(buf), 20, 20, width=572, height=750)
    c.save()


def _write_docx(path: Path, title: str, kv_rows: list[tuple[str, str]], notes: list[str], table_rows: list[list[str]] | None = None) -> None:
    doc = DocxDocument()
    doc.core_properties.title = title
    doc.add_heading(title, level=1)
    for note in notes:
        doc.add_paragraph(note)
    kv_table = doc.add_table(rows=len(kv_rows), cols=2)
    for i, (k, v) in enumerate(kv_rows):
        kv_table.rows[i].cells[0].text = k
        kv_table.rows[i].cells[1].text = v
    if table_rows:
        doc.add_heading("Details", level=2)
        t = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, val in enumerate(row):
                t.rows[r_idx].cells[c_idx].text = val
    doc.save(path)


def build_all() -> None:
    _ensure_dirs()

    # 1. HR - text PDF (Offer Letter)
    _write_text_pdf(
        SAMPLES_DIR / "hr_offer_letter_001.pdf",
        "OFFER LETTER - NORTHSTAR SYSTEMS",
        [
            "Employee Onboarding Document",
            "---",
            "Employee Name: Priya Sharma",
            "Email: priya.sharma@northstar.io",
            "Phone: +91-9845011223",
            "Role: Senior Backend Engineer",
            "Department: Platform Engineering",
            "Joining Date: 2027-02-01",
            "Location: Bengaluru",
            "Annual Salary: INR 2400000",
            "---",
            "Please sign and return this offer letter prior to your date of joining.",
        ],
    )

    # 2. HR - DOCX (Employee Onboarding Form)
    _write_docx(
        SAMPLES_DIR / "hr_onboarding_form_002.docx",
        "Employee Onboarding Form",
        [
            ("Employee Name", "Aarav Mehta"),
            ("Email", "aarav.mehta@northstar.io"),
            ("Phone", "+91-9811223344"),
            ("Department", "Data Platform"),
            ("Designation", "Analytics Engineer"),
            ("Date of Joining", "2027-01-20"),
            ("Location", "Hyderabad"),
            ("Annual Salary", "INR 1850000"),
        ],
        ["New hire onboarding intake form for HR records and payroll provisioning."],
    )

    # 3. HR - Scanned PDF (Offer Letter scan)
    _write_scanned_pdf(
        SAMPLES_DIR / "hr_scanned_offer_003.pdf",
        "EMPLOYMENT OFFER LETTER",
        [
            "Confidential HR Onboarding Copy (Scanned)",
            "---",
            "Candidate Name: Maya Nair",
            "Email: maya.nair@northstar.io",
            "Phone: +91-9900112288",
            "Role: Product Designer",
            "Department: Design",
            "Joining Date: 2027-02-15",
            "Location: Pune",
            "Annual Salary: INR 1600000",
        ],
    )

    # 4. Procurement - Text PDF (Purchase Order)
    _write_text_pdf(
        SAMPLES_DIR / "procurement_po_001.pdf",
        "PURCHASE ORDER",
        [
            "PO Number: PO-1001",
            "Vendor: Apex Cloud Hardware Pvt Ltd",
            "PO Date: 2026-12-18",
            "Delivery Date: 2027-01-10",
            "Payment Terms: Net 30",
            "Currency: INR",
            "---",
            "Item | Qty | Unit Price | Total",
            "GPU Workstation Node | 2 | 42500 | 85000",
            "---",
            "Total Amount: INR 85000",
        ],
    )

    # 5. Procurement - DOCX (Vendor Registration)
    _write_docx(
        SAMPLES_DIR / "procurement_vendor_reg_002.docx",
        "Vendor Registration Form",
        [
            ("Vendor Name", "Orion Logistics LLP"),
            ("Email", "billing@orionlogistics.in"),
            ("Phone", "+91-8044556677"),
            ("Tax ID", "29AABCO1234F1Z5"),
            ("Address", "42 Indiranagar 100ft Rd, Bengaluru 560038"),
            ("Category", "Logistics & Freight"),
            ("Payment Terms", "Net 45"),
        ],
        ["Vendor onboarding and master-data registration request for Procurement approval."],
    )

    # 6. Procurement - PNG scan (Purchase Order image)
    _write_png_scan(
        SAMPLES_DIR / "procurement_po_scan_003.png",
        "PURCHASE ORDER (SCANNED COPY)",
        [
            "PO Number: PO-2048",
            "Vendor: Vertex Office Supplies",
            "PO Date: 2026-12-21",
            "Delivery Date: 2027-01-05",
            "Payment Terms: Net 15",
            "---",
            "Total Amount: USD 4200",
        ],
    )

    # 7. Finance - Text PDF (Invoice)
    _write_text_pdf(
        SAMPLES_DIR / "finance_invoice_001.pdf",
        "TAX INVOICE",
        [
            "Invoice Number: INV-1001",
            "Vendor: ABC Consulting Ltd",
            "Vendor Address: 18 MG Road, Mumbai 400001",
            "Invoice Date: 2026-12-20",
            "Due Date: 2027-01-19",
            "PO Reference: PO-1001",
            "---",
            "Description | Qty | Rate | Amount",
            "Cloud Architecture Review | 1 | 105932 | 105932",
            "GST 18% | 1 | 19068 | 19068",
            "---",
            "Tax Amount: INR 19068",
            "Total Amount: INR 125000",
        ],
    )

    # 8. Finance - Scanned PDF (Invoice scan)
    _write_scanned_pdf(
        SAMPLES_DIR / "finance_invoice_scan_002.pdf",
        "INVOICE - SCANNED COPY",
        [
            "Invoice Number: INV-2042",
            "Vendor: Meridian Data Services",
            "Vendor Address: 9 Cyber City, Gurugram 122002",
            "Invoice Date: 2026-12-22",
            "Due Date: 2027-01-21",
            "Tax Amount: INR 9000",
            "Total Amount: INR 59000",
        ],
    )

    # 9. Finance - PNG scan (Expense Receipt)
    _write_png_scan(
        SAMPLES_DIR / "finance_receipt_003.png",
        "TRAVEL EXPENSE RECEIPT",
        [
            "Receipt Number: EXP-7712",
            "Vendor: Indigo Airlines",
            "Date: 2026-12-23",
            "Category: Travel",
            "Description: Flight BLR to DEL client workshop",
            "---",
            "Amount Paid: INR 8450",
        ],
    )

    # Test-data edge case: invalid invoice missing required amount
    _write_text_pdf(
        TEST_DATA_DIR / "invalid_invoice_missing_amount.pdf",
        "INVOICE DRAFT",
        [
            "Invoice Number: INV-ERR-01",
            "Vendor: Incomplete Corp",
            "Invoice Date: 2026-12-29",
            "Notes: Pending final amount confirmation from client.",
        ],
    )

    # Evaluation dataset + expected JSONs
    dataset = [
        {
            "document": "hr_offer_letter_001.pdf",
            "relative_path": "documents/samples/hr_offer_letter_001.pdf",
            "expected_domain": "hr_onboarding",
            "expected_document_type": "offer_letter",
            "expected_extraction_method": "native",
            "expected_tool": "create_employee",
            "required_fields": ["name", "email"],
            "expected_fields": {
                "name": "Priya Sharma",
                "email": "priya.sharma@northstar.io",
                "phone": "+91-9845011223",
                "role": "Senior Backend Engineer",
                "department": "Platform Engineering",
                "joining_date": "2027-02-01",
                "salary": 2400000.0,
                "currency": "INR",
                "location": "Bengaluru",
            },
        },
        {
            "document": "hr_onboarding_form_002.docx",
            "relative_path": "documents/samples/hr_onboarding_form_002.docx",
            "expected_domain": "hr_onboarding",
            "expected_document_type": "employee_onboarding",
            "expected_extraction_method": "native",
            "expected_tool": "create_employee",
            "required_fields": ["name", "email"],
            "expected_fields": {
                "name": "Aarav Mehta",
                "email": "aarav.mehta@northstar.io",
                "phone": "+91-9811223344",
                "role": "Analytics Engineer",
                "department": "Data Platform",
                "joining_date": "2027-01-20",
                "salary": 1850000.0,
                "currency": "INR",
                "location": "Hyderabad",
            },
        },
        {
            "document": "hr_scanned_offer_003.pdf",
            "relative_path": "documents/samples/hr_scanned_offer_003.pdf",
            "expected_domain": "hr_onboarding",
            "expected_document_type": "offer_letter",
            "expected_extraction_method": "textract",
            "expected_tool": "create_employee",
            "required_fields": ["name", "email"],
            "expected_fields": {
                "name": "Maya Nair",
                "email": "maya.nair@northstar.io",
                "phone": "+91-9900112288",
                "role": "Product Designer",
                "department": "Design",
                "joining_date": "2027-02-15",
                "salary": 1600000.0,
                "currency": "INR",
                "location": "Pune",
            },
        },
        {
            "document": "procurement_po_001.pdf",
            "relative_path": "documents/samples/procurement_po_001.pdf",
            "expected_domain": "procurement",
            "expected_document_type": "purchase_order",
            "expected_extraction_method": "native",
            "expected_tool": "create_purchase_order",
            "required_fields": ["po_number", "vendor", "amount", "currency"],
            "expected_fields": {
                "po_number": "PO-1001",
                "vendor": "Apex Cloud Hardware Pvt Ltd",
                "amount": 85000.0,
                "currency": "INR",
                "po_date": "2026-12-18",
                "delivery_date": "2027-01-10",
                "payment_terms": "Net 30",
            },
        },
        {
            "document": "procurement_vendor_reg_002.docx",
            "relative_path": "documents/samples/procurement_vendor_reg_002.docx",
            "expected_domain": "procurement",
            "expected_document_type": "vendor_registration",
            "expected_extraction_method": "native",
            "expected_tool": "create_vendor",
            "required_fields": ["vendor_name"],
            "expected_fields": {
                "vendor_name": "Orion Logistics LLP",
                "email": "billing@orionlogistics.in",
                "phone": "+91-8044556677",
                "tax_id": "29AABCO1234F1Z5",
                "address": "42 Indiranagar 100ft Rd, Bengaluru 560038",
                "category": "Logistics & Freight",
                "payment_terms": "Net 45",
            },
        },
        {
            "document": "procurement_po_scan_003.png",
            "relative_path": "documents/samples/procurement_po_scan_003.png",
            "expected_domain": "procurement",
            "expected_document_type": "purchase_order",
            "expected_extraction_method": "textract",
            "expected_tool": "create_purchase_order",
            "required_fields": ["po_number", "vendor", "amount", "currency"],
            "expected_fields": {
                "po_number": "PO-2048",
                "vendor": "Vertex Office Supplies",
                "amount": 4200.0,
                "currency": "USD",
                "po_date": "2026-12-21",
                "delivery_date": "2027-01-05",
                "payment_terms": "Net 15",
            },
        },
        {
            "document": "finance_invoice_001.pdf",
            "relative_path": "documents/samples/finance_invoice_001.pdf",
            "expected_domain": "finance",
            "expected_document_type": "invoice",
            "expected_extraction_method": "native",
            "expected_tool": "create_invoice",
            "required_fields": ["invoice_number", "vendor", "amount", "currency"],
            "expected_fields": {
                "invoice_number": "INV-1001",
                "vendor": "ABC Consulting Ltd",
                "amount": 125000.0,
                "currency": "INR",
                "tax_amount": 19068.0,
                "po_reference": "PO-1001",
                "invoice_date": "2026-12-20",
                "due_date": "2027-01-19",
            },
        },
        {
            "document": "finance_invoice_scan_002.pdf",
            "relative_path": "documents/samples/finance_invoice_scan_002.pdf",
            "expected_domain": "finance",
            "expected_document_type": "invoice",
            "expected_extraction_method": "textract",
            "expected_tool": "create_invoice",
            "required_fields": ["invoice_number", "vendor", "amount", "currency"],
            "expected_fields": {
                "invoice_number": "INV-2042",
                "vendor": "Meridian Data Services",
                "amount": 59000.0,
                "currency": "INR",
                "tax_amount": 9000.0,
                "invoice_date": "2026-12-22",
                "due_date": "2027-01-21",
            },
        },
        {
            "document": "finance_receipt_003.png",
            "relative_path": "documents/samples/finance_receipt_003.png",
            "expected_domain": "finance",
            "expected_document_type": "receipt",
            "expected_extraction_method": "textract",
            "expected_tool": "record_expense",
            "required_fields": ["expense_reference", "vendor", "amount", "currency"],
            "expected_fields": {
                "expense_reference": "EXP-7712",
                "vendor": "Indigo Airlines",
                "amount": 8450.0,
                "currency": "INR",
                "category": "Travel",
                "expense_date": "2026-12-23",
            },
        },
    ]

    (EVAL_DATASET_DIR / "eval_dataset.json").write_text(
        json.dumps(dataset, indent=2), encoding="utf-8"
    )
    for item in dataset:
        stem = Path(item["document"]).stem
        (EVAL_EXPECTED_DIR / f"{stem}.json").write_text(
            json.dumps(item, indent=2), encoding="utf-8"
        )

    print(f"Generated {len(dataset)} sample docs and evaluation fixtures.")


if __name__ == "__main__":
    build_all()
