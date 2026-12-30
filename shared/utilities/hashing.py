import hashlib
import json
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json_hash(payload: dict[str, Any]) -> str:
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def build_idempotency_key(document_id: str, content_hash: str, scope: str = "default") -> str:
    raw = f"{scope}:{document_id}:{content_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_business_idempotency_key(tool_name: str, payload: dict[str, Any]) -> str:
    key_fields: dict[str, Any] = {"tool": tool_name}
    for candidate in (
        "invoice_number",
        "po_number",
        "expense_reference",
        "email",
        "vendor_name",
        "tax_id",
        "employee_id",
        "vendor_id",
        "invoice_id",
    ):
        val = payload.get(candidate)
        if val is not None and str(val).strip():
            key_fields[candidate] = str(val).strip().lower()
    if len(key_fields) == 1:
        key_fields["payload_hash"] = canonical_json_hash(payload)
    return canonical_json_hash(key_fields)
