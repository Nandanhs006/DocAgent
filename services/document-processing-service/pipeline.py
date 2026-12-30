import json
import time
from typing import Any

import httpx
from detector import detect_file_type, select_extraction_method
from native_extractor import extract_docx_native, extract_pdf_native
from textract_adapter import TextractAdapter

from shared.config.settings import Settings
from shared.logging import get_logger, log_event
from shared.schemas import (
    DocumentUploadedEvent,
    ExtractionMethod,
    NormalizedDocument,
    ProcessingStatus,
    QueueMessage,
)
from shared.utilities import (
    EventBusAdapter,
    LocalFileEventBusAdapter,
    StateStore,
    StorageAdapter,
    TransientError,
    build_idempotency_key,
    retry_async,
)

SERVICE_NAME = "document-processing-service"

DOMAIN_TO_PRODUCT = {
    "hr_onboarding": "hr-data-product",
    "procurement": "procurement-data-product",
    "finance": "finance-data-product",
}


class DocumentPipeline:
    def __init__(
        self,
        *,
        settings: Settings,
        storage: StorageAdapter,
        event_bus: EventBusAdapter,
        state_store: StateStore,
        textract: TextractAdapter,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.event_bus = event_bus
        self.state_store = state_store
        self.textract = textract
        self.logger = get_logger(SERVICE_NAME, settings.log_level)
        self._external_client = http_client

    def _parse_event(self, raw_body: str) -> DocumentUploadedEvent:
        parsed = json.loads(raw_body)
        # Unwrap SNS envelope if present
        if "Message" in parsed and isinstance(parsed["Message"], str):
            inner = json.loads(parsed["Message"])
        elif "message" in parsed and isinstance(parsed["message"], str):
            inner = json.loads(parsed["message"])
        else:
            inner = parsed
        return DocumentUploadedEvent.model_validate(inner)

    def _extract_document(
        self,
        event: DocumentUploadedEvent,
        data: bytes,
    ) -> NormalizedDocument:
        file_type = detect_file_type(event.key or event.filename)
        method, diagnostics = select_extraction_method(
            file_type,
            data,
            min_chars_per_page=self.settings.scanned_pdf_min_chars_per_page,
        )
        if method == ExtractionMethod.NATIVE:
            if file_type.value == "pdf":
                doc = extract_pdf_native(
                    event.document_id, event.bucket, event.key, data, event.content_hash
                )
            else:
                doc = extract_docx_native(
                    event.document_id, event.bucket, event.key, data, event.content_hash
                )
        else:
            doc = self.textract.analyze(
                event.document_id, event.bucket, event.key, file_type, data, event.content_hash
            )
        doc.metadata["detection"] = diagnostics
        return doc

    async def _post_json(self, url: str, payload: dict[str, Any]) -> dict[str, Any]:
        async def _call() -> dict[str, Any]:
            if self._external_client is not None:
                resp = await self._external_client.post(
                    url, json=payload, timeout=self.settings.request_timeout_seconds
                )
            else:
                async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                    resp = await client.post(url, json=payload)
            if resp.status_code in (429, 502, 503, 504):
                raise TransientError(f"Transient HTTP {resp.status_code} from {url}: {resp.text[:200]}")
            resp.raise_for_status()
            return resp.json()

        return await retry_async(
            _call,
            max_attempts=self.settings.max_retry_attempts,
            base_delay=0.2,
            max_delay=2.0,
            retryable_exceptions=(TransientError, httpx.TimeoutException, httpx.ConnectError),
        )

    async def process_message(self, message: QueueMessage) -> dict[str, Any]:
        started = time.perf_counter()
        event = self._parse_event(message.body)
        document_id = event.document_id
        content_hash = event.content_hash

        # Ensure state record exists even if message arrived directly via S3/SQS
        self.state_store.create_document(
            document_id=document_id,
            filename=event.filename,
            source_uri=f"s3://{event.bucket}/{event.key}",
            content_hash=content_hash,
            file_type=event.filename.rsplit(".", 1)[-1].lower() if "." in event.filename else "",
            status=ProcessingStatus.QUEUED,
        )

        # Idempotency check for duplicate SQS delivery
        idem_key = build_idempotency_key(document_id, content_hash, scope="processing")
        if self.state_store.check_idempotency(idem_key) is not None:
            self.event_bus.delete_message(self.settings.sqs_queue_name, message.receipt_handle)
            log_event(
                self.logger,
                SERVICE_NAME,
                "Duplicate SQS delivery skipped (idempotent)",
                document_id=document_id,
                status="SKIPPED_DUPLICATE",
            )
            return {"document_id": document_id, "status": "DUPLICATE_SKIPPED"}

        try:
            # 1. Fetch & Extract
            self.state_store.update_state(
                document_id,
                ProcessingStatus.EXTRACTING,
                retry_count=max(0, message.receive_count - 1),
                note=f"Attempt {message.receive_count}",
            )
            raw_bytes = self.storage.get_object(event.bucket, event.key)
            normalized = self._extract_document(event, raw_bytes)

            if not normalized.text.strip():
                raise ValueError("Document extraction returned empty text.")

            self.state_store.update_state(
                document_id,
                ProcessingStatus.EXTRACTING,
                extraction_method=normalized.extraction_method.value,
                page_count=normalized.page_count,
                normalized_preview=normalized.text[:1200],
                note=f"Extracted via {normalized.extraction_method.value}",
            )

            # 2. Classify & Extract structured fields via extraction-service (Bedrock Claude Opus 4.8)
            extraction = await self._post_json(
                f"{self.settings.extraction_service_url}/extract",
                normalized.model_dump(mode="json"),
            )
            self.state_store.update_state(
                document_id,
                ProcessingStatus.CLASSIFIED,
                domain=extraction.get("domain"),
                document_type=extraction.get("document_type"),
                confidence=extraction.get("confidence"),
                model_used=extraction.get("model_used"),
                note=f"Classified as {extraction.get('domain')}/{extraction.get('document_type')}",
            )
            self.state_store.update_state(
                document_id,
                ProcessingStatus.STRUCTURED,
                extracted_data=extraction.get("extracted_data", {}),
                selected_mcp_tool=extraction.get("recommended_tool"),
                note=f"Recommended tool: {extraction.get('recommended_tool')}",
            )

            # 3. Deterministic validation + LLM-as-a-Judge via evaluation-service
            eval_payload = {
                "document_id": document_id,
                "source_text": normalized.text,
                "extraction": extraction,
                "run_judge": True,
            }
            evaluation = await self._post_json(
                f"{self.settings.evaluation_service_url}/evaluate",
                eval_payload,
            )
            eval_score = float(evaluation.get("overall_score", 0.0))
            eval_passed = bool(evaluation.get("passed", False))
            self.state_store.update_state(
                document_id,
                ProcessingStatus.EVALUATED,
                evaluation_score=eval_score,
                evaluation_passed=eval_passed,
                evaluation_details=evaluation,
                note=f"Evaluation score={eval_score:.2f} passed={eval_passed}",
            )

            if not eval_passed or not extraction.get("recommended_tool"):
                err = "Evaluation/schema validation failed; blocked downstream MCP write."
                self.state_store.update_state(
                    document_id,
                    ProcessingStatus.FAILED_VALIDATION,
                    error_message=err,
                    note=err,
                )
                self.state_store.record_idempotency(
                    idem_key, document_id, content_hash, scope="processing", response_payload={"status": "FAILED_VALIDATION"}
                )
                self.event_bus.delete_message(self.settings.sqs_queue_name, message.receipt_handle)
                log_event(
                    self.logger,
                    SERVICE_NAME,
                    err,
                    document_id=document_id,
                    status=ProcessingStatus.FAILED_VALIDATION.value,
                    extraction_method=normalized.extraction_method.value,
                    model=extraction.get("model_used"),
                    classification=f"{extraction.get('domain')}/{extraction.get('document_type')}",
                    evaluation_score=eval_score,
                )
                return {"document_id": document_id, "status": ProcessingStatus.FAILED_VALIDATION.value}

            # 4. Route validated extraction via extraction-service MCP client -> standalone mcp-service
            route_req = {
                "document_id": document_id,
                "tool_name": extraction["recommended_tool"],
                "arguments": extraction.get("tool_arguments") or extraction.get("extracted_data", {}),
                "idempotency_key": build_idempotency_key(document_id, content_hash, scope="mcp_write"),
                "caller_service": "extraction-service",
                "domain": extraction.get("domain"),
                "confidence": extraction.get("confidence"),
            }
            self.state_store.update_state(
                document_id,
                ProcessingStatus.MCP_ROUTED,
                selected_mcp_tool=extraction["recommended_tool"],
                target_data_product=DOMAIN_TO_PRODUCT.get(extraction.get("domain", "")),
                note=f"Calling MCP tool {extraction['recommended_tool']}",
            )
            mcp_resp = await self._post_json(
                f"{self.settings.extraction_service_url}/route",
                route_req,
            )

            if not mcp_resp.get("success"):
                err = mcp_resp.get("error") or "MCP tool execution failed."
                self.state_store.update_state(
                    document_id,
                    ProcessingStatus.FAILED_MCP,
                    mcp_response=mcp_resp,
                    error_message=err,
                    note=err,
                )
                self.event_bus.delete_message(self.settings.sqs_queue_name, message.receipt_handle)
                return {"document_id": document_id, "status": ProcessingStatus.FAILED_MCP.value, "error": err}

            record_id = mcp_resp.get("record_id")
            target_product = mcp_resp.get("target_product") or DOMAIN_TO_PRODUCT.get(
                extraction.get("domain", "")
            )
            self.state_store.update_state(
                document_id,
                ProcessingStatus.PERSISTED,
                downstream_record_id=record_id,
                target_data_product=target_product,
                mcp_response=mcp_resp,
                error_message=None,
                note=f"Persisted to {target_product} (record={record_id}, duplicate={mcp_resp.get('duplicate', False)})",
            )
            self.state_store.record_idempotency(
                idem_key,
                document_id,
                content_hash,
                scope="processing",
                record_id=record_id,
                response_payload={"status": ProcessingStatus.PERSISTED.value, "record_id": record_id},
            )
            self.event_bus.delete_message(self.settings.sqs_queue_name, message.receipt_handle)

            elapsed_ms = (time.perf_counter() - started) * 1000
            log_event(
                self.logger,
                SERVICE_NAME,
                "Document pipeline completed",
                document_id=document_id,
                status=ProcessingStatus.PERSISTED.value,
                processing_time_ms=elapsed_ms,
                extraction_method=normalized.extraction_method.value,
                model=extraction.get("model_used"),
                classification=f"{extraction.get('domain')}/{extraction.get('document_type')}",
                mcp_tool=extraction["recommended_tool"],
                evaluation_score=eval_score,
            )
            return {
                "document_id": document_id,
                "status": ProcessingStatus.PERSISTED.value,
                "extraction_method": normalized.extraction_method.value,
                "domain": extraction.get("domain"),
                "document_type": extraction.get("document_type"),
                "mcp_tool": extraction["recommended_tool"],
                "record_id": record_id,
                "evaluation_score": eval_score,
            }

        except (TransientError, httpx.TimeoutException, httpx.ConnectError) as exc:
            retry_count = message.receive_count
            err_msg = f"Transient failure (attempt {retry_count}/{self.settings.sqs_max_receive_count}): {exc}"
            self.state_store.update_state(
                document_id,
                ProcessingStatus.QUEUED,
                retry_count=retry_count,
                error_message=err_msg,
                note=err_msg,
            )
            if isinstance(self.event_bus, LocalFileEventBusAdapter):
                if retry_count >= self.settings.sqs_max_receive_count:
                    self.event_bus.send_to_dlq(self.settings.sqs_dlq_name, message.body, reason=err_msg)
                    self.event_bus.delete_message(self.settings.sqs_queue_name, message.receipt_handle)
                    self.state_store.update_state(
                        document_id,
                        ProcessingStatus.FAILED_PERSISTENCE,
                        error_message=f"Moved to DLQ: {err_msg}",
                        note="Dead-lettered after max retries",
                    )
                else:
                    self.event_bus.release_message(
                        self.settings.sqs_queue_name,
                        message.receipt_handle,
                        delay_seconds=min(5.0, 0.5 * (2 ** (retry_count - 1))),
                    )
            log_event(
                self.logger,
                SERVICE_NAME,
                err_msg,
                document_id=document_id,
                status="RETRYING",
                error=str(exc),
            )
            return {"document_id": document_id, "status": "RETRYING", "error": str(exc)}

        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            self.state_store.update_state(
                document_id,
                ProcessingStatus.FAILED_EXTRACTION,
                retry_count=message.receive_count,
                error_message=err_msg,
                note=err_msg,
            )
            self.event_bus.send_to_dlq(self.settings.sqs_dlq_name, message.body, reason=err_msg)
            self.event_bus.delete_message(self.settings.sqs_queue_name, message.receipt_handle)
            log_event(
                self.logger,
                SERVICE_NAME,
                "Document processing failed and moved to DLQ",
                document_id=document_id,
                status=ProcessingStatus.FAILED_EXTRACTION.value,
                error=err_msg,
            )
            return {"document_id": document_id, "status": ProcessingStatus.FAILED_EXTRACTION.value, "error": err_msg}
