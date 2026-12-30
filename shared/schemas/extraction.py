from typing import Any, Literal

from pydantic import BaseModel, Field

from shared.schemas.documents import Domain


class EmployeeData(BaseModel):
    name: str = Field(..., min_length=1)
    email: str = Field(..., min_length=3)
    phone: str | None = None
    department: str | None = None
    role: str | None = None
    joining_date: str | None = None
    salary: float | None = Field(default=None, ge=0)
    currency: str | None = "INR"
    location: str | None = None
    tax_id: str | None = None


class VendorData(BaseModel):
    vendor_name: str = Field(..., min_length=1)
    email: str | None = None
    phone: str | None = None
    tax_id: str | None = None
    address: str | None = None
    category: str | None = None
    payment_terms: str | None = None


class PurchaseOrderData(BaseModel):
    po_number: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    po_date: str | None = None
    delivery_date: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    payment_terms: str | None = None


class InvoiceData(BaseModel):
    invoice_number: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    invoice_date: str | None = None
    due_date: str | None = None
    tax_amount: float | None = Field(default=None, ge=0)
    po_reference: str | None = None
    vendor_address: str | None = None
    line_items: list[dict[str, Any]] = Field(default_factory=list)


class ExpenseData(BaseModel):
    expense_reference: str = Field(..., min_length=1)
    vendor: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)
    currency: str = Field(default="INR", min_length=3, max_length=3)
    category: str = "general"
    expense_date: str | None = None
    description: str | None = None


ALLOWED_TOOL_NAMES = Literal[
    "create_employee",
    "update_employee",
    "get_employee",
    "create_vendor",
    "update_vendor",
    "create_purchase_order",
    "get_vendor",
    "create_invoice",
    "update_invoice",
    "record_expense",
    "get_invoice",
]

DOMAIN_TO_TOOLS: dict[Domain, list[str]] = {
    Domain.HR_ONBOARDING: ["create_employee", "update_employee", "get_employee"],
    Domain.PROCUREMENT: [
        "create_vendor",
        "update_vendor",
        "create_purchase_order",
        "get_vendor",
    ],
    Domain.FINANCE: [
        "create_invoice",
        "update_invoice",
        "record_expense",
        "get_invoice",
    ],
    Domain.UNKNOWN: [],
}

REQUIRED_FIELDS_BY_TOOL: dict[str, list[str]] = {
    "create_employee": ["name", "email"],
    "update_employee": ["employee_id"],
    "get_employee": ["employee_id"],
    "create_vendor": ["vendor_name"],
    "update_vendor": ["vendor_id"],
    "create_purchase_order": ["po_number", "vendor", "amount", "currency"],
    "get_vendor": ["vendor_id"],
    "create_invoice": ["invoice_number", "vendor", "amount", "currency"],
    "update_invoice": ["invoice_id"],
    "record_expense": ["expense_reference", "vendor", "amount", "currency"],
    "get_invoice": ["invoice_id"],
}

DOC_TYPE_TO_TOOL: dict[str, str] = {
    "offer_letter": "create_employee",
    "employee_onboarding": "create_employee",
    "identity_document": "update_employee",
    "bank_details_form": "update_employee",
    "tax_declaration": "update_employee",
    "employment_contract": "create_employee",
    "vendor_registration": "create_vendor",
    "purchase_order": "create_purchase_order",
    "vendor_quotation": "create_vendor",
    "vendor_contract": "update_vendor",
    "vendor_tax_document": "update_vendor",
    "invoice": "create_invoice",
    "receipt": "record_expense",
    "credit_note": "update_invoice",
    "debit_note": "update_invoice",
    "payment_request": "record_expense",
    "tax_document": "record_expense",
}


class ExtractionResult(BaseModel):
    document_id: str
    domain: Domain
    document_type: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    recommended_tool: str
    tool_arguments: dict[str, Any] = Field(default_factory=dict)
    reasoning: str = ""
    model_used: str = ""
    extraction_method: str = ""
    raw_validation_errors: list[str] = Field(default_factory=list)


class ExtractionRequest(BaseModel):
    document_id: str
    source_uri: str
    file_type: str
    extraction_method: str
    text: str
    tables: list[dict[str, Any]] = Field(default_factory=list)
    key_values: dict[str, str] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    content_hash: str = ""
