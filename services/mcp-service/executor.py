import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError

from shared.config.settings import Settings
from shared.logging import get_logger, log_event
from shared.schemas import (
    EmployeeData,
    ExpenseData,
    InvoiceData,
    MCPAuditRecord,
    MCPToolDescriptor,
    MCPToolRequest,
    MCPToolResponse,
    PurchaseOrderData,
    VendorData,
)
from shared.utilities import TransientError, build_business_idempotency_key, retry_async

SERVICE_NAME = "mcp-service"
VALID_CURRENCIES = {"INR", "USD", "EUR", "GBP", "AUD", "CAD", "SGD", "JPY"}


class EmployeeUpdateArgs(BaseModel):
    employee_id: str = Field(..., min_length=1)
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    department: str | None = None
    role: str | None = None
    joining_date: str | None = None
    salary: float | None = Field(default=None, ge=0)
    currency: str | None = None
    location: str | None = None
    tax_id: str | None = None


class EmployeeLookupArgs(BaseModel):
    employee_id: str = Field(..., min_length=1)


class VendorUpdateArgs(BaseModel):
    vendor_id: str = Field(..., min_length=1)
    vendor_name: str | None = None
    email: str | None = None
    phone: str | None = None
    tax_id: str | None = None
    address: str | None = None
    category: str | None = None
    payment_terms: str | None = None


class VendorLookupArgs(BaseModel):
    vendor_id: str = Field(..., min_length=1)


class InvoiceUpdateArgs(BaseModel):
    invoice_id: str = Field(..., min_length=1)
    vendor: str | None = None
    amount: float | None = Field(default=None, gt=0)
    currency: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    tax_amount: float | None = Field(default=None, ge=0)
    po_reference: str | None = None
    status: str | None = None
    vendor_address: str | None = None


class InvoiceLookupArgs(BaseModel):
    invoice_id: str = Field(..., min_length=1)


class ToolSpec:
    def __init__(
        self,
        name: str,
        domain: str,
        description: str,
        schema: type[BaseModel],
        product_name: str,
        method: str,
        path_template: str,
        record_id_field: str,
    ) -> None:
        self.name = name
        self.domain = domain
        self.description = description
        self.schema = schema
        self.product_name = product_name
        self.method = method
        self.path_template = path_template
        self.record_id_field = record_id_field


def build_tool_registry(settings: Settings) -> dict[str, ToolSpec]:
    return {
        # HR tools
        "create_employee": ToolSpec(
            name="create_employee",
            domain="hr_onboarding",
            description="Create a new employee record in the HR Onboarding data product.",
            schema=EmployeeData,
            product_name="hr-data-product",
            method="POST",
            path_template=f"{settings.hr_product_url.rstrip('/')}/employees",
            record_id_field="employee_id",
        ),
        "update_employee": ToolSpec(
            name="update_employee",
            domain="hr_onboarding",
            description="Update an existing employee record in the HR Onboarding data product.",
            schema=EmployeeUpdateArgs,
            product_name="hr-data-product",
            method="PUT",
            path_template=f"{settings.hr_product_url.rstrip('/')}/employees/{{employee_id}}",
            record_id_field="employee_id",
        ),
        "get_employee": ToolSpec(
            name="get_employee",
            domain="hr_onboarding",
            description="Retrieve an employee record by employee_id from the HR data product.",
            schema=EmployeeLookupArgs,
            product_name="hr-data-product",
            method="GET",
            path_template=f"{settings.hr_product_url.rstrip('/')}/employees/{{employee_id}}",
            record_id_field="employee_id",
        ),
        # Procurement tools
        "create_vendor": ToolSpec(
            name="create_vendor",
            domain="procurement",
            description="Register a new vendor in the Procurement data product.",
            schema=VendorData,
            product_name="procurement-data-product",
            method="POST",
            path_template=f"{settings.procurement_product_url.rstrip('/')}/vendors",
            record_id_field="vendor_id",
        ),
        "update_vendor": ToolSpec(
            name="update_vendor",
            domain="procurement",
            description="Update an existing vendor in the Procurement data product.",
            schema=VendorUpdateArgs,
            product_name="procurement-data-product",
            method="PUT",
            path_template=f"{settings.procurement_product_url.rstrip('/')}/vendors/{{vendor_id}}",
            record_id_field="vendor_id",
        ),
        "create_purchase_order": ToolSpec(
            name="create_purchase_order",
            domain="procurement",
            description="Create a purchase order in the Procurement data product.",
            schema=PurchaseOrderData,
            product_name="procurement-data-product",
            method="POST",
            path_template=f"{settings.procurement_product_url.rstrip('/')}/purchase-orders",
            record_id_field="po_id",
        ),
        "get_vendor": ToolSpec(
            name="get_vendor",
            domain="procurement",
            description="Retrieve a vendor record by vendor_id from the Procurement data product.",
            schema=VendorLookupArgs,
            product_name="procurement-data-product",
            method="GET",
            path_template=f"{settings.procurement_product_url.rstrip('/')}/vendors/{{vendor_id}}",
            record_id_field="vendor_id",
        ),
        # Finance tools
        "create_invoice": ToolSpec(
            name="create_invoice",
            domain="finance",
            description="Create an invoice in the Finance & Accounts Payable data product.",
            schema=InvoiceData,
            product_name="finance-data-product",
            method="POST",
            path_template=f"{settings.finance_product_url.rstrip('/')}/invoices",
            record_id_field="invoice_id",
        ),
        "update_invoice": ToolSpec(
            name="update_invoice",
            domain="finance",
            description="Update an existing invoice in the Finance data product.",
            schema=InvoiceUpdateArgs,
            product_name="finance-data-product",
            method="PUT",
            path_template=f"{settings.finance_product_url.rstrip('/')}/invoices/{{invoice_id}}",
            record_id_field="invoice_id",
        ),
        "record_expense": ToolSpec(
            name="record_expense",
            domain="finance",
            description="Record a receipt or expense in the Finance data product.",
            schema=ExpenseData,
            product_name="finance-data-product",
            method="POST",
            path_template=f"{settings.finance_product_url.rstrip('/')}/expenses",
            record_id_field="expense_id",
        ),
        "get_invoice": ToolSpec(
            name="get_invoice",
            domain="finance",
            description="Retrieve an invoice by invoice_id from the Finance data product.",
            schema=InvoiceLookupArgs,
            product_name="finance-data-product",
            method="GET",
            path_template=f"{settings.finance_product_url.rstrip('/')}/invoices/{{invoice_id}}",
            record_id_field="invoice_id",
        ),
    }


def _check_business_rules(tool_name: str, data: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if "currency" in data and data["currency"] is not None:
        curr = str(data["currency"]).upper()
        if curr not in VALID_CURRENCIES:
            errors.append(f"Unsupported currency code '{curr}'. Allowed: {sorted(VALID_CURRENCIES)}")
    if "email" in data and data["email"] is not None:
        email = str(data["email"]).strip()
        if "@" not in email or "." not in email.split("@")[-1]:
            errors.append(f"Invalid email format '{email}'.")
    if "amount" in data and data["amount"] is not None and float(data["amount"]) <= 0:
        errors.append("Amount must be strictly positive.")
    if "tax_amount" in data and data["tax_amount"] is not None and "amount" in data and data["amount"] is not None:
        if float(data["tax_amount"]) > float(data["amount"]):
            errors.append("tax_amount cannot exceed total amount.")
    if tool_name == "create_invoice" and data.get("invoice_number"):
        if len(str(data["invoice_number"]).strip()) < 3:
            errors.append("invoice_number must be at least 3 characters.")
    if tool_name == "create_purchase_order" and data.get("po_number"):
        if len(str(data["po_number"]).strip()) < 3:
            errors.append("po_number must be at least 3 characters.")
    return errors


class MCPToolExecutor:
    """
    Safety boundary enforcing allowlists, schema validation, business rules,
    idempotency, and audit logging before invoking downstream data product APIs.
    """

    def __init__(self, settings: Settings, http_client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.registry = build_tool_registry(settings)
        self.logger = get_logger(SERVICE_NAME, settings.log_level)
        self._http_client = http_client
        self._idempotency_cache: dict[str, MCPToolResponse] = {}
        self._audit_log: list[MCPAuditRecord] = []

    def list_descriptors(self) -> list[MCPToolDescriptor]:
        return [
            MCPToolDescriptor(
                name=spec.name,
                domain=spec.domain,
                description=spec.description,
                input_schema=spec.schema.model_json_schema(),
                target_endpoint=f"{spec.method} {spec.path_template}",
            )
            for spec in self.registry.values()
        ]

    def list_audit(self, limit: int = 100) -> list[MCPAuditRecord]:
        return list(reversed(self._audit_log[-limit:]))

    def _record_audit(self, resp: MCPToolResponse) -> None:
        self._audit_log.append(
            MCPAuditRecord(
                audit_id=f"aud-{uuid.uuid4().hex[:10]}",
                document_id=resp.document_id,
                tool_name=resp.tool_name,
                target_product=resp.target_product,
                idempotency_key=resp.idempotency_key,
                status="SUCCESS" if resp.success else "REJECTED",
                duplicate=resp.duplicate,
                record_id=resp.record_id,
                error=resp.error,
                timestamp=datetime.now(UTC),
            )
        )

    async def execute(self, req: MCPToolRequest) -> MCPToolResponse:
        spec = self.registry.get(req.tool_name)
        if spec is None:
            resp = MCPToolResponse(
                success=False,
                tool_name=req.tool_name,
                document_id=req.document_id,
                idempotency_key=req.idempotency_key,
                error=f"Tool '{req.tool_name}' is not registered or permitted.",
            )
            self._record_audit(resp)
            return resp

        # Reject cross-domain tool mismatch when domain metadata is explicitly passed
        if req.domain and req.domain != "unknown" and req.domain != spec.domain:
            resp = MCPToolResponse(
                success=False,
                tool_name=req.tool_name,
                document_id=req.document_id,
                idempotency_key=req.idempotency_key,
                target_product=spec.product_name,
                error=f"Domain permission mismatch: document domain '{req.domain}' cannot invoke '{req.tool_name}' ({spec.domain}).",
            )
            self._record_audit(resp)
            return resp

        # Strict schema validation
        try:
            validated = spec.schema.model_validate(req.arguments)
            payload = validated.model_dump(exclude_none=True)
        except ValidationError as exc:
            val_errors = [
                f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()
            ]
            resp = MCPToolResponse(
                success=False,
                tool_name=req.tool_name,
                document_id=req.document_id,
                idempotency_key=req.idempotency_key,
                target_product=spec.product_name,
                error="Input schema validation failed.",
                validation_errors=val_errors,
            )
            self._record_audit(resp)
            return resp

        # Business rule enforcement
        rule_errors = _check_business_rules(req.tool_name, payload)
        if rule_errors:
            resp = MCPToolResponse(
                success=False,
                tool_name=req.tool_name,
                document_id=req.document_id,
                idempotency_key=req.idempotency_key,
                target_product=spec.product_name,
                error="Business constraint validation failed.",
                validation_errors=rule_errors,
            )
            self._record_audit(resp)
            return resp

        # Idempotency check (only for write operations)
        business_key = build_business_idempotency_key(req.tool_name, payload)
        if spec.method in ("POST", "PUT"):
            cached = self._idempotency_cache.get(req.idempotency_key) or self._idempotency_cache.get(business_key)
            if cached is not None:
                dup_resp = cached.model_copy(
                    update={
                        "document_id": req.document_id,
                        "idempotency_key": req.idempotency_key,
                        "duplicate": True,
                    }
                )
                self._record_audit(dup_resp)
                return dup_resp

        # Resolve target URL and attach document provenance
        url = spec.path_template
        if "{employee_id}" in url:
            url = url.format(employee_id=payload.pop("employee_id"))
        elif "{vendor_id}" in url:
            url = url.format(vendor_id=payload.pop("vendor_id"))
        elif "{invoice_id}" in url:
            url = url.format(invoice_id=payload.pop("invoice_id"))

        if spec.method in ("POST", "PUT"):
            payload["source_document_id"] = req.document_id

        headers = {"X-Idempotency-Key": req.idempotency_key}

        async def _call() -> httpx.Response:
            if self._http_client is not None:
                r = await self._http_client.request(
                    spec.method,
                    url,
                    json=payload if spec.method != "GET" else None,
                    headers=headers,
                    timeout=self.settings.request_timeout_seconds,
                )
            else:
                async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                    r = await client.request(
                        spec.method,
                        url,
                        json=payload if spec.method != "GET" else None,
                        headers=headers,
                    )
            if r.status_code in (429, 502, 503, 504):
                raise TransientError(f"Transient HTTP {r.status_code} from {spec.product_name}")
            return r

        try:
            http_resp = await retry_async(
                _call,
                max_attempts=self.settings.max_retry_attempts,
                base_delay=0.2,
                max_delay=2.0,
                retryable_exceptions=(TransientError, httpx.TimeoutException, httpx.ConnectError),
            )
            if http_resp.status_code >= 400:
                resp = MCPToolResponse(
                    success=False,
                    tool_name=req.tool_name,
                    document_id=req.document_id,
                    idempotency_key=req.idempotency_key,
                    target_product=spec.product_name,
                    error=f"Data product returned HTTP {http_resp.status_code}: {http_resp.text[:300]}",
                )
                self._record_audit(resp)
                return resp

            data = http_resp.json()
            record_id = data.get(spec.record_id_field)
            is_dup = bool(data.get("duplicate", False))
            resp = MCPToolResponse(
                success=True,
                tool_name=req.tool_name,
                document_id=req.document_id,
                idempotency_key=req.idempotency_key,
                duplicate=is_dup,
                target_product=spec.product_name,
                record_id=record_id,
                data=data,
            )
            if spec.method == "POST":
                self._idempotency_cache[req.idempotency_key] = resp
                self._idempotency_cache[business_key] = resp
            self._record_audit(resp)
            log_event(
                self.logger,
                SERVICE_NAME,
                "MCP tool executed",
                document_id=req.document_id,
                mcp_tool=req.tool_name,
                status="SUCCESS",
                extra={"target_product": spec.product_name, "record_id": record_id, "duplicate": is_dup},
            )
            return resp
        except Exception as exc:
            resp = MCPToolResponse(
                success=False,
                tool_name=req.tool_name,
                document_id=req.document_id,
                idempotency_key=req.idempotency_key,
                target_product=spec.product_name,
                error=f"Downstream call failed: {exc}",
            )
            self._record_audit(resp)
            return resp
