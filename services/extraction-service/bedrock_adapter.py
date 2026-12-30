import json
import re
from abc import ABC, abstractmethod
from typing import Any

import boto3
from pydantic import ValidationError

from shared.config.settings import Settings
from shared.schemas import (
    DOC_TYPE_TO_TOOL,
    REQUIRED_FIELDS_BY_TOOL,
    Domain,
    EmployeeData,
    ExpenseData,
    ExtractionRequest,
    ExtractionResult,
    InvoiceData,
    PurchaseOrderData,
    VendorData,
)
from shared.utilities import TransientError

TOOL_TO_SCHEMA = {
    "create_employee": EmployeeData,
    "create_vendor": VendorData,
    "create_purchase_order": PurchaseOrderData,
    "create_invoice": InvoiceData,
    "record_expense": ExpenseData,
}

BEDROCK_EXTRACTION_TOOL = {
    "toolSpec": {
        "name": "submit_document_extraction",
        "description": (
            "Submit structured classification, extracted fields, missing fields, confidence, "
            "and recommended MCP tool for a business document."
        ),
        "inputSchema": {
            "json": {
                "type": "object",
                "properties": {
                    "domain": {
                        "type": "string",
                        "enum": ["hr_onboarding", "procurement", "finance", "unknown"],
                    },
                    "document_type": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "extracted_data": {"type": "object"},
                    "missing_fields": {"type": "array", "items": {"type": "string"}},
                    "recommended_tool": {
                        "type": "string",
                        "enum": list(REQUIRED_FIELDS_BY_TOOL.keys()) + [""],
                    },
                    "tool_arguments": {"type": "object"},
                    "reasoning": {"type": "string"},
                },
                "required": [
                    "domain",
                    "document_type",
                    "confidence",
                    "extracted_data",
                    "missing_fields",
                    "recommended_tool",
                    "tool_arguments",
                ],
            }
        },
    }
}

SYSTEM_PROMPT = """You are DocAgent's document intelligence engine.
Given normalized document text, tables, and key-value pairs (extracted via native parser or OCR),
classify the document into one of three business domains:
- hr_onboarding (offer_letter, employee_onboarding, identity_document, bank_details_form, tax_declaration, employment_contract)
- procurement (vendor_registration, purchase_order, vendor_quotation, vendor_contract, vendor_tax_document)
- finance (invoice, receipt, credit_note, debit_note, payment_request, tax_document)

Extract all structured fields accurately without inventing missing values.
List any missing required fields in missing_fields.
Select the appropriate MCP tool (never write directly to databases).
Always invoke the `submit_document_extraction` tool with strictly typed JSON.
"""


def validate_tool_payload(tool_name: str, payload: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Return (missing_required_fields, schema_validation_errors)."""
    required = REQUIRED_FIELDS_BY_TOOL.get(tool_name, [])
    missing = [f for f in required if payload.get(f) in (None, "", [])]
    errors: list[str] = []
    model_cls = TOOL_TO_SCHEMA.get(tool_name)
    if model_cls is not None:
        try:
            model_cls.model_validate(payload)
        except ValidationError as exc:
            for err in exc.errors():
                loc = ".".join(str(x) for x in err["loc"])
                errors.append(f"{loc}: {err['msg']}")
    return missing, errors


class LLMExtractorAdapter(ABC):
    @abstractmethod
    def extract(self, req: ExtractionRequest) -> ExtractionResult:
        """Classify document and extract validated structured payload."""


class BedrockClaudeAdapter(LLMExtractorAdapter):
    """Amazon Bedrock Converse API adapter targeting Claude Opus 4.8."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        kwargs: dict[str, Any] = {"region_name": settings.aws_region}
        if settings.cloud_mode == "localstack" and settings.aws_endpoint_url:
            kwargs["endpoint_url"] = settings.aws_endpoint_url
        self.client = boto3.client("bedrock-runtime", **kwargs)

    def _build_user_prompt(self, req: ExtractionRequest) -> str:
        payload = {
            "document_id": req.document_id,
            "file_type": req.file_type,
            "text": req.text[:24000],
            "tables": req.tables[:20],
            "key_values": req.key_values,
        }
        return (
            "Analyze the following normalized document and call `submit_document_extraction`.\n\n"
            + json.dumps(payload, indent=2)
        )

    def extract(self, req: ExtractionRequest) -> ExtractionResult:
        try:
            response = self.client.converse(
                modelId=self.settings.bedrock_model_id,
                system=[{"text": SYSTEM_PROMPT}],
                messages=[
                    {
                        "role": "user",
                        "content": [{"text": self._build_user_prompt(req)}],
                    }
                ],
                toolConfig={
                    "tools": [BEDROCK_EXTRACTION_TOOL],
                    "toolChoice": {"tool": {"name": "submit_document_extraction"}},
                },
                inferenceConfig={
                    "maxTokens": self.settings.bedrock_max_tokens,
                    "temperature": self.settings.bedrock_temperature,
                },
            )
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            if any(k in msg for k in ("Throttling", "ServiceUnavailable", "InternalServer", "Timeout")):
                raise TransientError(f"Transient Bedrock failure: {msg}") from exc
            raise

        tool_input: dict[str, Any] | None = None
        for block in response.get("output", {}).get("message", {}).get("content", []):
            tu = block.get("toolUse")
            if tu and tu.get("name") == "submit_document_extraction":
                tool_input = tu.get("input", {})
                break

        if not tool_input:
            raise ValueError("Bedrock model did not invoke submit_document_extraction tool.")

        recommended_tool = str(tool_input.get("recommended_tool") or "")
        extracted_data = dict(tool_input.get("extracted_data") or {})
        tool_args = dict(tool_input.get("tool_arguments") or extracted_data)
        missing, val_errors = validate_tool_payload(recommended_tool, tool_args)
        combined_missing = sorted(set(list(tool_input.get("missing_fields") or []) + missing))

        return ExtractionResult(
            document_id=req.document_id,
            domain=Domain(tool_input.get("domain", "unknown")),
            document_type=str(tool_input.get("document_type", "unknown")),
            confidence=float(tool_input.get("confidence", 0.0)),
            extracted_data=extracted_data,
            missing_fields=combined_missing,
            recommended_tool=recommended_tool,
            tool_arguments=tool_args,
            reasoning=str(tool_input.get("reasoning", "")),
            model_used=self.settings.bedrock_model_id,
            extraction_method=req.extraction_method,
            raw_validation_errors=val_errors,
        )


def _clean_amount(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = re.sub(r"(?i)\b(inr|usd|eur|gbp|rs\.?|total|amount)\b", "", raw)
    cleaned = cleaned.replace(",", "").replace("₹", "").replace("$", "").replace("€", "").strip()
    m = re.search(r"-?\d+(?:\.\d{1,2})?", cleaned)
    if not m:
        return None
    return float(m.group(0))


def _detect_currency(text: str, raw_hint: str = "") -> str:
    combined = f"{raw_hint} {text}"
    if re.search(r"\bUSD\b|\$", combined):
        return "USD"
    if re.search(r"\bEUR\b|€", combined):
        return "EUR"
    if re.search(r"\bGBP\b|£", combined):
        return "GBP"
    if re.search(r"\bINR\b|₹|\bRs\.?\b", combined):
        return "INR"
    return "INR"


def _kv_lookup(kv: dict[str, str], text: str, patterns: list[str]) -> str | None:
    # Prefer exact matches in pattern priority order, then fallback regex search
    for pat in patterns:
        for key, val in kv.items():
            k_low = key.lower().strip()
            if re.fullmatch(pat, k_low) and val.strip():
                return val.strip()
    for pat in patterns:
        m = re.search(rf"(?im)^\s*(?:{pat})\s*[:\-]\s*(.+?)\s*$", text)
        if m:
            return m.group(1).strip()
    for pat in patterns:
        for key, val in kv.items():
            k_low = key.lower().strip()
            if re.search(rf"\b(?:{pat})\b", k_low) and val.strip():
                if pat == r"amount" and "tax" in k_low:
                    continue
                return val.strip()
    return None


def _extract_line_items(tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for table in tables:
        headers = [str(h).strip().lower() for h in table.get("headers", [])]
        if len(headers) < 2:
            continue
        if any(h in ("item", "description", "qty", "quantity", "amount", "price", "rate", "total") for h in headers):
            for row in table.get("rows", []):
                if not any(str(c).strip() for c in row):
                    continue
                entry = {}
                for i, h in enumerate(headers):
                    if i < len(row):
                        entry[h or f"col_{i}"] = str(row[i]).strip()
                items.append(entry)
    return items


class LocalHeuristicExtractor(LLMExtractorAdapter):
    """
    Content-based local extractor used when LLM_MODE=mock (offline dev & tests).
    Reads only the normalized text, tables, and key-value pairs — never filenames.
    """

    def _score_domains(self, text: str) -> tuple[Domain, str, dict[str, int]]:
        low = text.lower()
        scores = {
            Domain.HR_ONBOARDING: 0,
            Domain.PROCUREMENT: 0,
            Domain.FINANCE: 0,
        }
        hr_terms = {
            "offer letter": 6,
            "onboarding": 5,
            "employee": 3,
            "joining date": 5,
            "date of joining": 5,
            "employment contract": 6,
            "designation": 3,
            "department": 2,
            "annual salary": 4,
            "ctc": 4,
            "compensation": 3,
            "bank details": 3,
            "tax declaration": 5,
            "candidate": 3,
        }
        proc_terms = {
            "purchase order": 7,
            "po number": 6,
            "po-": 3,
            "vendor registration": 7,
            "vendor onboarding": 6,
            "quotation": 5,
            "vendor contract": 6,
            "supplier": 3,
            "delivery date": 4,
            "payment terms": 2,
            "vendor id": 4,
            "vendor name": 3,
        }
        fin_terms = {
            "invoice": 7,
            "invoice number": 6,
            "inv-": 3,
            "receipt": 6,
            "credit note": 7,
            "debit note": 7,
            "payment request": 6,
            "tax amount": 4,
            "gst": 3,
            "due date": 4,
            "bill to": 4,
            "subtotal": 4,
            "total amount": 3,
            "expense reference": 6,
        }

        for term, w in hr_terms.items():
            if term in low:
                scores[Domain.HR_ONBOARDING] += w
        for term, w in proc_terms.items():
            if term in low:
                scores[Domain.PROCUREMENT] += w
        for term, w in fin_terms.items():
            if term in low:
                scores[Domain.FINANCE] += w

        # Tie-break invoice vs purchase order carefully: PO reference inside an invoice shouldn't override Invoice
        if re.search(r"\binvoice\s*(?:number|no\.?|#)\b", low):
            scores[Domain.FINANCE] += 5
        if re.search(r"\bpurchase\s*order\s*(?:number|no\.?|#)\b", low):
            scores[Domain.PROCUREMENT] += 5

        best_domain = max(scores, key=lambda d: scores[d])
        best_score = scores[best_domain]
        if best_score < 3:
            return Domain.UNKNOWN, "unknown", {k.value: v for k, v in scores.items()}

        if best_domain == Domain.HR_ONBOARDING:
            if "offer letter" in low:
                doc_type = "offer_letter"
            elif "employment contract" in low:
                doc_type = "employment_contract"
            elif "tax declaration" in low:
                doc_type = "tax_declaration"
            elif "bank details" in low:
                doc_type = "bank_details_form"
            else:
                doc_type = "employee_onboarding"
        elif best_domain == Domain.PROCUREMENT:
            if "vendor registration" in low or "vendor onboarding" in low:
                doc_type = "vendor_registration"
            elif "quotation" in low:
                doc_type = "vendor_quotation"
            elif "vendor contract" in low:
                doc_type = "vendor_contract"
            else:
                doc_type = "purchase_order"
        else:
            if "credit note" in low:
                doc_type = "credit_note"
            elif "debit note" in low:
                doc_type = "debit_note"
            elif "receipt" in low:
                doc_type = "receipt"
            elif "payment request" in low:
                doc_type = "payment_request"
            else:
                doc_type = "invoice"

        return best_domain, doc_type, {k.value: v for k, v in scores.items()}

    def _extract_hr(self, text: str, kv: dict[str, str]) -> dict[str, Any]:
        name = _kv_lookup(kv, text, [r"employee name", r"full name", r"candidate name", r"name"])
        email = _kv_lookup(kv, text, [r"email", r"email address", r"work email"])
        if not email:
            m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
            if m:
                email = m.group(0)
        phone = _kv_lookup(kv, text, [r"phone", r"phone number", r"mobile", r"contact"])
        department = _kv_lookup(kv, text, [r"department", r"team"])
        role = _kv_lookup(kv, text, [r"role", r"designation", r"position", r"job title"])
        joining_date = _kv_lookup(kv, text, [r"joining date", r"date of joining", r"start date"])
        salary_raw = _kv_lookup(kv, text, [r"annual salary", r"salary", r"ctc", r"compensation"])
        location = _kv_lookup(kv, text, [r"location", r"office", r"city"])
        currency = _detect_currency(text, salary_raw or "")

        return {
            k: v
            for k, v in {
                "name": name,
                "email": email,
                "phone": phone,
                "department": department,
                "role": role,
                "joining_date": joining_date,
                "salary": _clean_amount(salary_raw),
                "currency": currency,
                "location": location,
            }.items()
            if v is not None
        }

    def _extract_procurement(self, doc_type: str, text: str, kv: dict[str, str], tables: list[dict[str, Any]]) -> dict[str, Any]:
        if doc_type == "vendor_registration":
            vendor_name = _kv_lookup(kv, text, [r"vendor name", r"company name", r"supplier name", r"vendor"])
            email = _kv_lookup(kv, text, [r"email", r"contact email"])
            if not email:
                m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
                if m:
                    email = m.group(0)
            phone = _kv_lookup(kv, text, [r"phone", r"contact number"])
            tax_id = _kv_lookup(kv, text, [r"tax id", r"gstin", r"gst number", r"pan", r"ein"])
            address = _kv_lookup(kv, text, [r"address", r"registered address"])
            category = _kv_lookup(kv, text, [r"category", r"vendor category", r"service category"])
            terms = _kv_lookup(kv, text, [r"payment terms", r"terms"])
            return {
                k: v
                for k, v in {
                    "vendor_name": vendor_name,
                    "email": email,
                    "phone": phone,
                    "tax_id": tax_id,
                    "address": address,
                    "category": category,
                    "payment_terms": terms,
                }.items()
                if v is not None
            }

        po_number = _kv_lookup(kv, text, [r"po number", r"purchase order number", r"po #", r"po no\.?"])
        if not po_number:
            m = re.search(r"\b(PO-\d{3,})\b", text, re.IGNORECASE)
            if m:
                po_number = m.group(1).upper()
        vendor = _kv_lookup(kv, text, [r"vendor", r"vendor name", r"supplier"])
        amount_raw = _kv_lookup(kv, text, [r"total amount", r"po amount", r"order total", r"amount", r"total"])
        po_date = _kv_lookup(kv, text, [r"po date", r"order date", r"date"])
        delivery_date = _kv_lookup(kv, text, [r"delivery date", r"expected delivery"])
        terms = _kv_lookup(kv, text, [r"payment terms"])
        currency = _detect_currency(text, amount_raw or "")
        items = _extract_line_items(tables)
        return {
            k: v
            for k, v in {
                "po_number": po_number,
                "vendor": vendor,
                "amount": _clean_amount(amount_raw),
                "currency": currency,
                "po_date": po_date,
                "delivery_date": delivery_date,
                "payment_terms": terms,
                "items": items,
            }.items()
            if v is not None
        }

    def _extract_finance(self, doc_type: str, text: str, kv: dict[str, str], tables: list[dict[str, Any]]) -> dict[str, Any]:
        if doc_type in ("receipt", "payment_request"):
            ref = _kv_lookup(kv, text, [r"expense reference", r"receipt number", r"receipt #", r"reference", r"ref no\.?"])
            if not ref:
                m = re.search(r"\b((?:REC|EXP|PAY)-\d{3,})\b", text, re.IGNORECASE)
                if m:
                    ref = m.group(1).upper()
            vendor = _kv_lookup(kv, text, [r"vendor", r"merchant", r"payee", r"paid to"])
            amount_raw = _kv_lookup(kv, text, [r"total amount", r"amount paid", r"amount", r"total"])
            category = _kv_lookup(kv, text, [r"category", r"expense category"]) or "general"
            expense_date = _kv_lookup(kv, text, [r"date", r"expense date", r"receipt date"])
            desc = _kv_lookup(kv, text, [r"description", r"purpose", r"memo"])
            return {
                k: v
                for k, v in {
                    "expense_reference": ref,
                    "vendor": vendor,
                    "amount": _clean_amount(amount_raw),
                    "currency": _detect_currency(text, amount_raw or ""),
                    "category": category,
                    "expense_date": expense_date,
                    "description": desc,
                }.items()
                if v is not None
            }

        inv_num = _kv_lookup(kv, text, [r"invoice number", r"invoice #", r"invoice no\.?"])
        if not inv_num:
            m = re.search(r"\b(INV-\d{3,})\b", text, re.IGNORECASE)
            if m:
                inv_num = m.group(1).upper()
        vendor = _kv_lookup(kv, text, [r"vendor", r"vendor name", r"from", r"supplier"])
        amount_raw = _kv_lookup(kv, text, [r"total amount", r"grand total", r"amount due", r"invoice total", r"amount", r"total"])
        tax_raw = _kv_lookup(kv, text, [r"tax amount", r"gst", r"tax", r"vat"])
        inv_date = _kv_lookup(kv, text, [r"invoice date", r"date"])
        due_date = _kv_lookup(kv, text, [r"due date", r"payment due"])
        po_ref = _kv_lookup(kv, text, [r"po reference", r"po number", r"reference po"])
        vendor_addr = _kv_lookup(kv, text, [r"vendor address", r"address"])
        line_items = _extract_line_items(tables)
        return {
            k: v
            for k, v in {
                "invoice_number": inv_num,
                "vendor": vendor,
                "amount": _clean_amount(amount_raw),
                "currency": _detect_currency(text, amount_raw or ""),
                "invoice_date": inv_date,
                "due_date": due_date,
                "tax_amount": _clean_amount(tax_raw),
                "po_reference": po_ref,
                "vendor_address": vendor_addr,
                "line_items": line_items,
            }.items()
            if v is not None
        }

    def extract(self, req: ExtractionRequest) -> ExtractionResult:
        domain, doc_type, scores = self._score_domains(req.text)
        kv = req.key_values or {}
        if domain == Domain.HR_ONBOARDING:
            extracted = self._extract_hr(req.text, kv)
        elif domain == Domain.PROCUREMENT:
            extracted = self._extract_procurement(doc_type, req.text, kv, req.tables)
        elif domain == Domain.FINANCE:
            extracted = self._extract_finance(doc_type, req.text, kv, req.tables)
        else:
            extracted = {}

        recommended_tool = DOC_TYPE_TO_TOOL.get(doc_type, "")
        missing, val_errors = validate_tool_payload(recommended_tool, extracted) if recommended_tool else ([], ["Unknown domain"])

        # Real confidence calculation based on domain signal strength & required field coverage
        required = REQUIRED_FIELDS_BY_TOOL.get(recommended_tool, [])
        coverage = 1.0 if not required else (len(required) - len(missing)) / len(required)
        sorted_scores = sorted(scores.values(), reverse=True)
        top_score = sorted_scores[0] if sorted_scores else 0
        runner_up = sorted_scores[1] if len(sorted_scores) > 1 else 0
        margin = (top_score - runner_up) / max(1, top_score)
        confidence = round(max(0.0, min(0.99, 0.25 + 0.55 * coverage + 0.20 * margin)), 3)
        if domain == Domain.UNKNOWN:
            confidence = 0.15

        return ExtractionResult(
            document_id=req.document_id,
            domain=domain,
            document_type=doc_type,
            confidence=confidence,
            extracted_data=extracted,
            missing_fields=missing,
            recommended_tool=recommended_tool,
            tool_arguments=extracted,
            reasoning=f"Domain scores={scores}; required_coverage={coverage:.2f}",
            model_used="local-heuristic-mock (Bedrock Claude Opus 4.8 adapter ready)",
            extraction_method=req.extraction_method,
            raw_validation_errors=val_errors,
        )


def build_extractor(settings: Settings) -> LLMExtractorAdapter:
    if settings.llm_mode == "bedrock":
        return BedrockClaudeAdapter(settings)
    return LocalHeuristicExtractor()
