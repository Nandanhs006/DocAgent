from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class MCPToolRequest(BaseModel):
    document_id: str
    tool_name: str
    arguments: dict[str, Any]
    idempotency_key: str
    caller_service: str = "extraction-service"
    domain: str | None = None
    confidence: float | None = None


class MCPToolResponse(BaseModel):
    success: bool
    tool_name: str
    document_id: str
    idempotency_key: str
    duplicate: bool = False
    target_product: str | None = None
    record_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    validation_errors: list[str] = Field(default_factory=list)
    executed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MCPAuditRecord(BaseModel):
    audit_id: str
    document_id: str
    tool_name: str
    target_product: str | None = None
    idempotency_key: str
    status: str
    duplicate: bool = False
    record_id: str | None = None
    error: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class MCPToolDescriptor(BaseModel):
    name: str
    domain: str
    description: str
    input_schema: dict[str, Any]
    target_endpoint: str
