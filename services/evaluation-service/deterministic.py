from typing import Any

from pydantic import ValidationError

from shared.schemas import (
    DOMAIN_TO_TOOLS,
    REQUIRED_FIELDS_BY_TOOL,
    DeterministicEvalResult,
    Domain,
    EmployeeData,
    ExpenseData,
    InvoiceData,
    PurchaseOrderData,
    VendorData,
)

TOOL_SCHEMAS = {
    "create_employee": EmployeeData,
    "create_vendor": VendorData,
    "create_purchase_order": PurchaseOrderData,
    "create_invoice": InvoiceData,
    "record_expense": ExpenseData,
}


def _values_match(expected: Any, actual: Any) -> bool:
    if expected is None and actual is None:
        return True
    if expected is None or actual is None:
        return False
    if isinstance(expected, (int, float)) or isinstance(actual, (int, float)):
        try:
            return abs(float(expected) - float(actual)) <= 0.01
        except (ValueError, TypeError):
            return False
    exp_s = " ".join(str(expected).strip().lower().split())
    act_s = " ".join(str(actual).strip().lower().split())
    if exp_s == act_s:
        return True
    return exp_s in act_s or act_s in exp_s if len(exp_s) >= 6 and len(act_s) >= 6 else False


def run_deterministic_eval(
    extraction: dict[str, Any],
    *,
    expected_domain: Domain | None = None,
    expected_document_type: str | None = None,
    expected_fields: dict[str, Any] | None = None,
    expected_tool: str | None = None,
) -> DeterministicEvalResult:
    pred_domain_raw = str(extraction.get("domain") or "unknown")
    try:
        pred_domain = Domain(pred_domain_raw)
    except ValueError:
        pred_domain = Domain.UNKNOWN

    pred_doc_type = str(extraction.get("document_type") or "")
    pred_tool = str(extraction.get("recommended_tool") or "")
    extracted_data = dict(extraction.get("extracted_data") or {})
    tool_args = dict(extraction.get("tool_arguments") or extracted_data)

    schema_errors: list[str] = []
    if pred_domain == Domain.UNKNOWN:
        schema_errors.append("Document domain could not be determined (unknown).")

    if not pred_tool:
        schema_errors.append("No MCP tool recommended.")
    else:
        allowed_for_domain = DOMAIN_TO_TOOLS.get(pred_domain, [])
        if pred_tool not in allowed_for_domain:
            schema_errors.append(
                f"Recommended tool '{pred_tool}' is not valid for domain '{pred_domain.value}'."
            )

    required_fields = REQUIRED_FIELDS_BY_TOOL.get(pred_tool, [])
    missing_required = [f for f in required_fields if tool_args.get(f) in (None, "", [])]
    req_completeness = (
        1.0
        if not required_fields
        else (len(required_fields) - len(missing_required)) / len(required_fields)
    )

    model_cls = TOOL_SCHEMAS.get(pred_tool)
    if model_cls is not None:
        try:
            model_cls.model_validate(tool_args)
        except ValidationError as exc:
            for e in exc.errors():
                loc = ".".join(str(x) for x in e["loc"])
                schema_errors.append(f"{loc}: {e['msg']}")

    schema_valid = len(schema_errors) == 0 and len(missing_required) == 0

    classification_correct = (
        (pred_domain == expected_domain) if expected_domain is not None else None
    )
    document_type_correct = (
        (pred_doc_type.lower() == expected_document_type.lower())
        if expected_document_type is not None
        else None
    )
    tool_selection_correct = (
        (pred_tool == expected_tool) if expected_tool is not None else None
    )

    mismatched: dict[str, dict[str, Any]] = {}
    if expected_fields:
        matches = 0
        for key, exp_val in expected_fields.items():
            act_val = extracted_data.get(key)
            if _values_match(exp_val, act_val):
                matches += 1
            else:
                mismatched[key] = {"expected": exp_val, "actual": act_val}
        field_accuracy = matches / len(expected_fields)

        # Tool argument correctness compares expected keys inside tool_arguments
        arg_matches = sum(
            1 for k, exp_v in expected_fields.items() if _values_match(exp_v, tool_args.get(k))
        )
        tool_arg_correctness = arg_matches / len(expected_fields)
    else:
        field_accuracy = req_completeness
        tool_arg_correctness = 1.0 if schema_valid else 0.0

    return DeterministicEvalResult(
        schema_valid=schema_valid,
        schema_errors=schema_errors,
        classification_correct=classification_correct,
        document_type_correct=document_type_correct,
        tool_selection_correct=tool_selection_correct,
        field_accuracy=round(field_accuracy, 4),
        required_field_completeness=round(req_completeness, 4),
        tool_argument_correctness=round(tool_arg_correctness, 4),
        missing_required_fields=missing_required,
        mismatched_fields=mismatched,
    )
