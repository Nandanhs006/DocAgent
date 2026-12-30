import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.schemas import (
    DocumentResultResponse,
    DocumentStateRecord,
    DocumentStatusResponse,
    DocumentUploadedEvent,
    ProcessingStatus,
    UploadResponse,
)
from shared.utilities import (
    StateStore,
    build_event_bus,
    build_storage_adapter,
    sha256_bytes,
)

SERVICE_NAME = "ingestion-service"
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".png", ".jpg", ".jpeg"}

settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)

storage = build_storage_adapter(settings)
event_bus = build_event_bus(settings)
state_store = StateStore(settings.state_database_url)


def _sanitize_filename(filename: str) -> str:
    base = Path(filename).name
    return re.sub(r"[^a-zA-Z0-9._-]", "_", base)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_event(
        logger,
        SERVICE_NAME,
        "Ingestion service started",
        extra={"cloud_mode": settings.cloud_mode, "bucket": settings.s3_bucket},
    )
    yield


app = FastAPI(
    title="DocAgent Ingestion Service",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {
        "service": SERVICE_NAME,
        "status": "ok",
        "cloud_mode": settings.cloud_mode,
        "bucket": settings.s3_bucket,
        "topic": settings.sns_topic_name,
        "queue_depth": event_bus.queue_depth(settings.sqs_queue_name),
        "dlq_depth": event_bus.queue_depth(settings.sqs_dlq_name),
    }


@app.post("/documents", response_model=UploadResponse, status_code=202)
async def upload_document(file: UploadFile = File(...)) -> UploadResponse:
    started = time.perf_counter()
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")

    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}",
        )

    body = await file.read()
    if not body:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    content_hash = sha256_bytes(body)
    document_id = f"doc-{uuid.uuid4().hex[:12]}"
    safe_name = _sanitize_filename(file.filename)
    key = f"{settings.s3_incoming_prefix.rstrip('/')}/{document_id}_{safe_name}"

    source_uri = storage.put_object(
        bucket=settings.s3_bucket,
        key=key,
        body=body,
        content_type=file.content_type or "application/octet-stream",
        metadata={"document_id": document_id, "content_hash": content_hash},
    )

    state_store.create_document(
        document_id=document_id,
        filename=file.filename,
        source_uri=source_uri,
        content_hash=content_hash,
        file_type=ext.lstrip("."),
        status=ProcessingStatus.UPLOADED,
    )

    event = DocumentUploadedEvent(
        document_id=document_id,
        bucket=settings.s3_bucket,
        key=key,
        event_type="ObjectCreated",
        filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        content_hash=content_hash,
        size_bytes=len(body),
    )

    event_bus.publish_event(
        topic_name=settings.sns_topic_name,
        payload=event.model_dump(mode="json"),
        subject="ObjectCreated",
        attributes={"document_id": document_id, "file_type": ext.lstrip(".")},
    )

    state_store.update_state(
        document_id,
        ProcessingStatus.QUEUED,
        note=f"Published ObjectCreated event to {settings.sns_topic_name}",
    )

    elapsed_ms = (time.perf_counter() - started) * 1000
    log_event(
        logger,
        SERVICE_NAME,
        "Document uploaded and queued asynchronously",
        document_id=document_id,
        status=ProcessingStatus.QUEUED.value,
        processing_time_ms=elapsed_ms,
        extra={"key": key, "size_bytes": len(body)},
    )

    return UploadResponse(
        document_id=document_id,
        status=ProcessingStatus.QUEUED,
        source_uri=source_uri,
        filename=file.filename,
        content_hash=content_hash,
    )


@app.get("/documents", response_model=list[DocumentStateRecord])
def list_documents(
    limit: int = Query(default=100, ge=1, le=500),
    status: str | None = Query(default=None),
) -> list[DocumentStateRecord]:
    return state_store.list_documents(limit=limit, status=status)


@app.get("/documents/{document_id}", response_model=DocumentStateRecord)
def get_document(document_id: str) -> DocumentStateRecord:
    record = state_store.get_document(document_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Document '{document_id}' not found.")
    return record


@app.get("/documents/{document_id}/status", response_model=DocumentStatusResponse)
def get_document_status(document_id: str) -> DocumentStatusResponse:
    record = state_store.get_document(document_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Document '{document_id}' not found.")
    return DocumentStatusResponse(
        document_id=record.document_id,
        status=record.status,
        retry_count=record.retry_count,
        extraction_method=record.extraction_method,
        domain=record.domain,
        document_type=record.document_type,
        selected_mcp_tool=record.selected_mcp_tool,
        target_data_product=record.target_data_product,
        evaluation_score=record.evaluation_score,
        error_message=record.error_message,
        updated_at=record.updated_at,
    )


@app.get("/documents/{document_id}/result", response_model=DocumentResultResponse)
def get_document_result(document_id: str) -> DocumentResultResponse:
    record = state_store.get_document(document_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Document '{document_id}' not found.")
    return DocumentResultResponse(
        document_id=record.document_id,
        filename=record.filename,
        status=record.status,
        source_uri=record.source_uri,
        extraction_method=record.extraction_method,
        model_used=record.model_used,
        domain=record.domain,
        document_type=record.document_type,
        confidence=record.confidence,
        extracted_data=record.extracted_data,
        selected_mcp_tool=record.selected_mcp_tool,
        target_data_product=record.target_data_product,
        downstream_record_id=record.downstream_record_id,
        evaluation_score=record.evaluation_score,
        evaluation_passed=record.evaluation_passed,
        evaluation_details=record.evaluation_details,
        mcp_response=record.mcp_response,
        error_message=record.error_message,
        retry_count=record.retry_count,
        status_history=record.status_history,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


@app.get("/queues/dlq")
def list_dlq(limit: int = Query(default=50, ge=1, le=200)) -> dict:
    messages = event_bus.list_dlq_messages(settings.sqs_dlq_name, limit=limit)
    return {"dlq_name": settings.sqs_dlq_name, "count": len(messages), "messages": messages}
