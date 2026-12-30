from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, select

from shared.models.db import (
    Base,
    DocumentStateRow,
    IdempotencyKeyRow,
    make_engine,
    make_session_factory,
)
from shared.schemas.documents import ProcessingStatus
from shared.schemas.state import DocumentStateRecord


class StateStore:
    """Shared persistence layer for document processing state and idempotency keys."""

    def __init__(self, database_url: str, schema: str | None = None) -> None:
        self.engine = make_engine(database_url, schema=schema)
        Base.metadata.create_all(self.engine)
        self.Session = make_session_factory(self.engine)

    def _to_record(self, row: DocumentStateRow) -> DocumentStateRecord:
        return DocumentStateRecord(
            document_id=row.document_id,
            filename=row.filename,
            source_uri=row.source_uri,
            content_hash=row.content_hash,
            file_type=row.file_type,
            status=ProcessingStatus(row.status),
            retry_count=row.retry_count,
            extraction_method=row.extraction_method,
            model_used=row.model_used,
            domain=row.domain,
            document_type=row.document_type,
            confidence=row.confidence,
            selected_mcp_tool=row.selected_mcp_tool,
            target_data_product=row.target_data_product,
            downstream_record_id=row.downstream_record_id,
            evaluation_score=row.evaluation_score,
            evaluation_passed=row.evaluation_passed,
            extracted_data=row.extracted_data or {},
            evaluation_details=row.evaluation_details or {},
            mcp_response=row.mcp_response or {},
            normalized_preview=row.normalized_preview or "",
            page_count=row.page_count,
            error_message=row.error_message,
            status_history=row.status_history or [],
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def create_document(
        self,
        document_id: str,
        filename: str,
        source_uri: str,
        content_hash: str,
        file_type: str,
        status: ProcessingStatus = ProcessingStatus.UPLOADED,
    ) -> DocumentStateRecord:
        now = datetime.now(UTC)
        with self.Session() as session:
            existing = session.get(DocumentStateRow, document_id)
            if existing:
                return self._to_record(existing)
            row = DocumentStateRow(
                document_id=document_id,
                filename=filename,
                source_uri=source_uri,
                content_hash=content_hash,
                file_type=file_type,
                status=status.value,
                status_history=[{"status": status.value, "timestamp": now.isoformat()}],
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return self._to_record(row)

    def update_state(
        self,
        document_id: str,
        status: ProcessingStatus,
        *,
        note: str | None = None,
        **fields: Any,
    ) -> DocumentStateRecord | None:
        now = datetime.now(UTC)
        with self.Session() as session:
            row = session.get(DocumentStateRow, document_id)
            if row is None:
                return None
            row.status = status.value
            row.updated_at = now
            history = list(row.status_history or [])
            entry: dict[str, Any] = {"status": status.value, "timestamp": now.isoformat()}
            if note:
                entry["note"] = note
            history.append(entry)
            row.status_history = history
            for key, value in fields.items():
                if hasattr(row, key):
                    setattr(row, key, value)
            session.commit()
            session.refresh(row)
            return self._to_record(row)

    def get_document(self, document_id: str) -> DocumentStateRecord | None:
        with self.Session() as session:
            row = session.get(DocumentStateRow, document_id)
            return self._to_record(row) if row else None

    def find_by_content_hash(self, content_hash: str) -> DocumentStateRecord | None:
        with self.Session() as session:
            stmt = (
                select(DocumentStateRow)
                .where(
                    DocumentStateRow.content_hash == content_hash,
                    DocumentStateRow.status == ProcessingStatus.PERSISTED.value,
                )
                .limit(1)
            )
            row = session.execute(stmt).scalar_one_or_none()
            return self._to_record(row) if row else None

    def list_documents(self, limit: int = 100, status: str | None = None) -> list[DocumentStateRecord]:
        with self.Session() as session:
            stmt = select(DocumentStateRow).order_by(desc(DocumentStateRow.created_at)).limit(limit)
            if status:
                stmt = stmt.where(DocumentStateRow.status == status)
            rows = session.execute(stmt).scalars().all()
            return [self._to_record(r) for r in rows]

    def check_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.Session() as session:
            row = session.get(IdempotencyKeyRow, idempotency_key)
            if row is None:
                return None
            return {
                "idempotency_key": row.idempotency_key,
                "document_id": row.document_id,
                "content_hash": row.content_hash,
                "scope": row.scope,
                "record_id": row.record_id,
                "response_payload": row.response_payload,
            }

    def record_idempotency(
        self,
        idempotency_key: str,
        document_id: str,
        content_hash: str = "",
        scope: str = "processing",
        record_id: str | None = None,
        response_payload: dict[str, Any] | None = None,
    ) -> None:
        with self.Session() as session:
            existing = session.get(IdempotencyKeyRow, idempotency_key)
            if existing:
                return
            session.add(
                IdempotencyKeyRow(
                    idempotency_key=idempotency_key,
                    document_id=document_id,
                    content_hash=content_hash,
                    scope=scope,
                    record_id=record_id,
                    response_payload=response_payload or {},
                )
            )
            session.commit()
