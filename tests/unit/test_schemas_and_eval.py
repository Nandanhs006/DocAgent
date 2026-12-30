import json

from conftest import load_svc_module

from shared.logging.logger import JsonFormatter
from shared.schemas import Domain


def test_deterministic_eval_flags_invalid_invoice_and_cross_domain_tool():
    det_mod = load_svc_module("evaluation-service", "deterministic", "t_eval_det")
    bad_extraction = {
        "domain": "finance",
        "document_type": "invoice",
        "confidence": 0.9,
        "recommended_tool": "create_employee",  # cross-domain mismatch!
        "extracted_data": {"invoice_number": "INV-1", "vendor": "Acme", "currency": "INR"},
        "tool_arguments": {"invoice_number": "INV-1", "vendor": "Acme", "currency": "INR"},
    }
    res = det_mod.run_deterministic_eval(bad_extraction, expected_domain=Domain.FINANCE)
    assert not res.schema_valid
    assert any("not valid for domain" in e for e in res.schema_errors)


def test_judge_penalizes_hallucinated_values():
    det_mod = load_svc_module("evaluation-service", "deterministic", "t_eval_det2")
    judge_mod = load_svc_module("evaluation-service", "judge", "t_eval_j")
    source_text = "INVOICE\nInvoice Number: INV-101\nVendor: Real Corp\nTotal Amount: INR 5000\n"
    hallucinated = {
        "domain": "finance",
        "document_type": "invoice",
        "confidence": 0.95,
        "recommended_tool": "create_invoice",
        "extracted_data": {
            "invoice_number": "INV-999",
            "vendor": "Ghost Enterprises LLC",
            "amount": 999999.0,
            "currency": "INR",
        },
        "tool_arguments": {
            "invoice_number": "INV-999",
            "vendor": "Ghost Enterprises LLC",
            "amount": 999999.0,
            "currency": "INR",
        },
    }
    det = det_mod.run_deterministic_eval(hallucinated)
    j = judge_mod.LocalRubricJudgeAdapter().judge(source_text, hallucinated, det)
    assert j.score < 0.8
    assert any("not clearly grounded" in issue for issue in j.issues)


def test_logger_redacts_sensitive_keys():
    import logging

    record = logging.LogRecord("test", logging.INFO, "", 0, "msg", (), None)
    record.service = "test-svc"
    record.fields = {
        "document_id": "doc-1",
        "aws_secret_access_key": "SUPERSECRET",
        "tax_id": "ABCDE1234F",
        "nested": {"password": "pw", "safe": "ok"},
    }
    formatted = json.loads(JsonFormatter().format(record))
    assert formatted["document_id"] == "doc-1"
    assert formatted["aws_secret_access_key"] == "[REDACTED]"
    assert formatted["tax_id"] == "[REDACTED]"
    assert formatted["nested"]["password"] == "[REDACTED]"
    assert formatted["nested"]["safe"] == "ok"
