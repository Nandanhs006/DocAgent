from pathlib import Path

import httpx
from conftest import load_svc_module

from shared.config import Settings
from shared.models import make_engine, make_session_factory
from shared.schemas import DocumentUploadedEvent, MCPToolRequest, ProcessingStatus
from shared.utilities import LocalFileEventBusAdapter, LocalStorageAdapter, StateStore, sha256_bytes

ROOT = Path(__file__).resolve().parent.parent.parent


async def test_full_pipeline_all_domains_and_validation_gate(tmp_path):
    settings = Settings(
        cloud_mode="local",
        textract_mode="mock",
        llm_mode="mock",
        local_cloud_dir=str(tmp_path),
        state_database_url=f"sqlite:///{(tmp_path / 'state.db').as_posix()}",
        hr_database_url=f"sqlite:///{(tmp_path / 'hr.db').as_posix()}",
        procurement_database_url=f"sqlite:///{(tmp_path / 'proc.db').as_posix()}",
        finance_database_url=f"sqlite:///{(tmp_path / 'fin.db').as_posix()}",
    )

    storage = LocalStorageAdapter(str(tmp_path))
    bus = LocalFileEventBusAdapter(str(tmp_path))
    state = StateStore(settings.state_database_url)

    textract_mod = load_svc_module("document-processing-service", "textract_adapter", "e2e_tex")
    pipe_mod = load_svc_module("document-processing-service", "pipeline", "e2e_pipe")
    ext_mod = load_svc_module("extraction-service", "main", "e2e_ext")
    eval_mod = load_svc_module("evaluation-service", "main", "e2e_eval")
    hr_mod = load_svc_module("hr-data-product", "main", "e2e_hr")
    proc_mod = load_svc_module("procurement-data-product", "main", "e2e_proc")
    fin_mod = load_svc_module("finance-data-product", "main", "e2e_fin")
    mcp_exec_mod = load_svc_module("mcp-service", "executor", "e2e_mcp_exec")

    hr_eng = make_engine(settings.hr_database_url, schema="hr")
    hr_mod.HRBase.metadata.create_all(hr_eng)
    hr_mod.SessionLocal = make_session_factory(hr_eng)

    proc_eng = make_engine(settings.procurement_database_url, schema="procurement")
    proc_mod.ProcurementBase.metadata.create_all(proc_eng)
    proc_mod.SessionLocal = make_session_factory(proc_eng)

    fin_eng = make_engine(settings.finance_database_url, schema="finance")
    fin_mod.FinanceBase.metadata.create_all(fin_eng)
    fin_mod.SessionLocal = make_session_factory(fin_eng)

    app_map = {
        "http://localhost:8011": hr_mod.app,
        "http://localhost:8012": proc_mod.app,
        "http://localhost:8013": fin_mod.app,
        "http://localhost:8003": ext_mod.app,
        "http://localhost:8004": eval_mod.app,
    }

    async def route_products(req: httpx.Request) -> httpx.Response:
        origin = f"{req.url.scheme}://{req.url.host}:{req.url.port}"
        transport = httpx.ASGITransport(app=app_map[origin])
        async with httpx.AsyncClient(transport=transport, base_url=origin) as c:
            return await c.request(req.method, req.url.path, content=req.content, headers=dict(req.headers))

    async with httpx.AsyncClient(transport=httpx.MockTransport(route_products)) as prod_client:
        mcp_exec = mcp_exec_mod.MCPToolExecutor(settings, http_client=prod_client)

        # Hook extraction-service's /route to MCPToolExecutor (mirrors real Streamable HTTP call)
        class _InProcessRouter:
            async def route(self, req: MCPToolRequest):
                return await mcp_exec.execute(req)

        ext_mod.mcp_router = _InProcessRouter()

        pipeline = pipe_mod.DocumentPipeline(
            settings=settings,
            storage=storage,
            event_bus=bus,
            state_store=state,
            textract=textract_mod.build_textract_adapter(settings),
            http_client=prod_client,
        )

        cases = [
            ("doc-hr-pdf", "documents/samples/hr_offer_letter_001.pdf", "native", "hr_onboarding", "PERSISTED"),
            ("doc-hr-docx", "documents/samples/hr_onboarding_form_002.docx", "native", "hr_onboarding", "PERSISTED"),
            ("doc-proc-pdf", "documents/samples/procurement_po_001.pdf", "native", "procurement", "PERSISTED"),
            ("doc-fin-scan", "documents/samples/finance_invoice_scan_002.pdf", "textract", "finance", "PERSISTED"),
            ("doc-bad-inv", "documents/test-data/invalid_invoice_missing_amount.pdf", "native", "finance", "FAILED_VALIDATION"),
        ]

        for doc_id, rel, _expected_method, _expected_domain, _expected_status in cases:
            p = ROOT / rel
            raw = p.read_bytes()
            key = f"incoming/{doc_id}_{p.name}"
            storage.put_object("document-intelligence", key, raw)
            state.create_document(doc_id, p.name, f"s3://document-intelligence/{key}", sha256_bytes(raw), p.suffix.lstrip("."))
            ev = DocumentUploadedEvent(
                document_id=doc_id,
                bucket="document-intelligence",
                key=key,
                filename=p.name,
                content_hash=sha256_bytes(raw),
                size_bytes=len(raw),
            )
            bus.publish_event("document-upload-topic", ev.model_dump(mode="json"))

        msgs = bus.receive_messages("document-processing-queue", max_messages=10, wait_time_seconds=0)
        assert len(msgs) == 5
        for msg in msgs:
            await pipeline.process_message(msg)

        for doc_id, _rel, expected_method, expected_domain, expected_status in cases:
            rec = state.get_document(doc_id)
            assert rec is not None
            assert rec.status == ProcessingStatus(expected_status), f"{doc_id}: got {rec.status} ({rec.error_message})"
            assert rec.extraction_method == expected_method
            assert rec.domain == expected_domain

        # Re-publish duplicate invoice event and verify idempotency prevents a second row
        dup_p = ROOT / "documents/samples/finance_invoice_scan_002.pdf"
        dup_raw = dup_p.read_bytes()
        dup_ev = DocumentUploadedEvent(
            document_id="doc-fin-scan",
            bucket="document-intelligence",
            key=f"incoming/doc-fin-scan_{dup_p.name}",
            filename=dup_p.name,
            content_hash=sha256_bytes(dup_raw),
            size_bytes=len(dup_raw),
        )
        bus.publish_event("document-upload-topic", dup_ev.model_dump(mode="json"))
        dup_msg = bus.receive_messages("document-processing-queue", max_messages=1, wait_time_seconds=0)[0]
        dup_res = await pipeline.process_message(dup_msg)
        assert dup_res["status"] == "DUPLICATE_SKIPPED"

        assert len((await prod_client.get("http://localhost:8011/employees")).json()) == 2
        assert len((await prod_client.get("http://localhost:8012/purchase-orders")).json()) == 1
        assert len((await prod_client.get("http://localhost:8013/invoices")).json()) == 1

    state.engine.dispose()
    hr_eng.dispose()
    proc_eng.dispose()
    fin_eng.dispose()
