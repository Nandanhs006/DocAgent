from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class FileType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    PNG = "png"
    JPG = "jpg"
    JPEG = "jpeg"


class ExtractionMethod(StrEnum):
    NATIVE = "native"
    TEXTRACT = "textract"


class Domain(StrEnum):
    HR_ONBOARDING = "hr_onboarding"
    PROCUREMENT = "procurement"
    FINANCE = "finance"
    UNKNOWN = "unknown"


class ProcessingStatus(StrEnum):
    UPLOADED = "UPLOADED"
    QUEUED = "QUEUED"
    EXTRACTING = "EXTRACTING"
    CLASSIFIED = "CLASSIFIED"
    STRUCTURED = "STRUCTURED"
    EVALUATED = "EVALUATED"
    MCP_ROUTED = "MCP_ROUTED"
    PERSISTED = "PERSISTED"
    FAILED_EXTRACTION = "FAILED_EXTRACTION"
    FAILED_VALIDATION = "FAILED_VALIDATION"
    FAILED_MCP = "FAILED_MCP"
    FAILED_PERSISTENCE = "FAILED_PERSISTENCE"


class DocumentSource(BaseModel):
    bucket: str
    key: str


class TableData(BaseModel):
    page: int = 1
    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)


class NormalizedDocument(BaseModel):
    document_id: str
    source_uri: str
    source: DocumentSource
    file_type: FileType
    extraction_method: ExtractionMethod
    text: str
    tables: list[TableData] = Field(default_factory=list)
    key_values: dict[str, str] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    content_hash: str = ""
    page_count: int = 1
    extracted_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DocumentUploadedEvent(BaseModel):
    document_id: str
    bucket: str
    key: str
    event_type: str = "ObjectCreated"
    filename: str
    content_type: str = "application/octet-stream"
    content_hash: str = ""
    size_bytes: int = 0
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class SNSEnvelope(BaseModel):
    message_id: str
    topic_arn: str
    subject: str = "ObjectCreated"
    message: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    attributes: dict[str, str] = Field(default_factory=dict)


class QueueMessage(BaseModel):
    message_id: str
    receipt_handle: str
    body: str
    receive_count: int = 1
    attributes: dict[str, Any] = Field(default_factory=dict)
