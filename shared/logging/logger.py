import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

REDACTED_KEYS = {
    "password",
    "secret",
    "token",
    "api_key",
    "aws_secret_access_key",
    "aws_access_key_id",
    "authorization",
    "bank_account",
    "account_number",
    "ssn",
    "tax_id",
    "pan",
    "raw_text",
}


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if k.lower() in REDACTED_KEYS or any(s in k.lower() for s in ("secret", "password")):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = _redact(v)
        return cleaned
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "service": getattr(record, "service", record.name),
            "message": record.getMessage(),
        }
        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            payload.update(_redact(extra_fields))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def get_logger(service_name: str, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(f"docagent.{service_name}")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger


def log_event(
    logger: logging.Logger,
    service: str,
    message: str,
    *,
    level: int = logging.INFO,
    document_id: str | None = None,
    status: str | None = None,
    processing_time_ms: float | None = None,
    extraction_method: str | None = None,
    model: str | None = None,
    classification: str | None = None,
    mcp_tool: str | None = None,
    evaluation_score: float | None = None,
    error: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    fields: dict[str, Any] = {}
    if document_id is not None:
        fields["document_id"] = document_id
        fields["correlation_id"] = document_id
    if status is not None:
        fields["status"] = status
    if processing_time_ms is not None:
        fields["processing_time_ms"] = round(processing_time_ms, 2)
    if extraction_method is not None:
        fields["extraction_method"] = extraction_method
    if model is not None:
        fields["model"] = model
    if classification is not None:
        fields["classification"] = classification
    if mcp_tool is not None:
        fields["mcp_tool"] = mcp_tool
    if evaluation_score is not None:
        fields["evaluation_score"] = evaluation_score
    if error is not None:
        fields["error"] = error
    if extra:
        fields.update(extra)
    logger.log(level, message, extra={"service": service, "fields": fields})
