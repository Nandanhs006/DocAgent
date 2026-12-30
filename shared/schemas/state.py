from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from shared.schemas.documents import ProcessingStatus


class DocumentStateRecord(BaseModel):
    document_id: str
    filename: str = ""
    source_uri: str = ""
    content_hash: str = ""
    file_type: str = ""
    status: ProcessingStatus = ProcessingStatus.UPLOADED
    retry_count: int = 0
    extraction_method: str | None = None
    model_used: str | None = None
    domain: str | None = None
    document_type: str | None = None
    confidence: float | None = None
    selected_mcp_tool: str | None = None
    target_data_product: str | None = None
    downstream_record_id: str | None = None
    evaluation_score: float | None = None
    evaluation_passed: bool | None = None
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    evaluation_details: dict[str, Any] = Field(default_factory=dict)
    mcp_response: dict[str, Any] = Field(default_factory=dict)
    normalized_preview: str = ""
    page_count: int | None = None
    error_message: str | None = None
    status_history: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class UploadResponse(BaseModel):
    document_id: str
    status: ProcessingStatus
    source_uri: str
    filename: str
    content_hash: str


class DocumentStatusResponse(BaseModel):
    document_id: str
    status: ProcessingStatus
    retry_count: int
    extraction_method: str | None = None
    domain: str | None = None
    document_type: str | None = None
    selected_mcp_tool: str | None = None
    target_data_product: str | None = None
    evaluation_score: float | None = None
    error_message: str | None = None
    updated_at: datetime


class DocumentResultResponse(BaseModel):
    document_id: str
    filename: str
    status: ProcessingStatus
    source_uri: str
    extraction_method: str | None = None
    model_used: str | None = None
    domain: str | None = None
    document_type: str | None = None
    confidence: float | None = None
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    selected_mcp_tool: str | None = None
    target_data_product: str | None = None
    downstream_record_id: str | None = None
    evaluation_score: float | None = None
    evaluation_passed: bool | None = None
    evaluation_details: dict[str, Any] = Field(default_factory=dict)
    mcp_response: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    retry_count: int = 0
    status_history: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
