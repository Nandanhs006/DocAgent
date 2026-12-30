import httpx
from conftest import load_svc_module

from shared.config import Settings
from shared.models import make_engine, make_session_factory
from shared.schemas import MCPToolRequest


async def test_mcp_safety_boundary_and_idempotency(tmp_path):
    settings = Settings(
        cloud_mode="local",
        hr_database_url=f"sqlite:///{(tmp_path / 'hr.db').as_posix()}",
        procurement_database_url=f"sqlite:///{(tmp_path / 'proc.db').as_posix()}",
        finance_database_url=f"sqlite:///{(tmp_path / 'fin.db').as_posix()}",
    )

    hr_mod = load_svc_module("hr-data-product", "main", "t_hr_app")
    proc_mod = load_svc_module("procurement-data-product", "main", "t_proc_app")
    fin_mod = load_svc_module("finance-data-product", "main", "t_fin_app")
    mcp_mod = load_svc_module("mcp-service", "executor", "t_mcp_exec")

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
    }

    async def route(req: httpx.Request) -> httpx.Response:
        origin = f"{req.url.scheme}://{req.url.host}:{req.url.port}"
        transport = httpx.ASGITransport(app=app_map[origin])
        async with httpx.AsyncClient(transport=transport, base_url=origin) as c:
            return await c.request(req.method, req.url.path, content=req.content, headers=dict(req.headers))

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as client:
        executor = mcp_mod.MCPToolExecutor(settings, http_client=client)

        # Unknown tool blocked
        unknown = await executor.execute(
            MCPToolRequest(document_id="d1", tool_name="drop_database", arguments={}, idempotency_key="k0")
        )
        assert not unknown.success

        # Cross-domain permission mismatch blocked
        mismatch = await executor.execute(
            MCPToolRequest(
                document_id="d2",
                tool_name="create_invoice",
                arguments={"invoice_number": "INV-1", "vendor": "X", "amount": 100, "currency": "INR"},
                idempotency_key="k1",
                domain="hr_onboarding",
            )
        )
        assert not mismatch.success
        assert "Domain permission mismatch" in (mismatch.error or "")

        # Bad business rule blocked (tax > total)
        bad_tax = await executor.execute(
            MCPToolRequest(
                document_id="d3",
                tool_name="create_invoice",
                arguments={"invoice_number": "INV-2", "vendor": "X", "amount": 100, "tax_amount": 150, "currency": "INR"},
                idempotency_key="k2",
            )
        )
        assert not bad_tax.success
        assert any("tax_amount" in e for e in bad_tax.validation_errors)

        # Valid create_invoice persists once; duplicate returns duplicate=True and same record_id
        first = await executor.execute(
            MCPToolRequest(
                document_id="d4",
                tool_name="create_invoice",
                arguments={"invoice_number": "INV-500", "vendor": "Acme", "amount": 5000, "currency": "INR"},
                idempotency_key="k3",
                domain="finance",
            )
        )
        second = await executor.execute(
            MCPToolRequest(
                document_id="d4",
                tool_name="create_invoice",
                arguments={"invoice_number": "INV-500", "vendor": "Acme", "amount": 5000, "currency": "INR"},
                idempotency_key="k3",
                domain="finance",
            )
        )
        assert first.success and not first.duplicate
        assert second.success and second.duplicate
        assert first.record_id == second.record_id

        # Verify only 1 invoice in Finance DB
        resp = await client.get("http://localhost:8013/invoices")
        assert len(resp.json()) == 1

    hr_eng.dispose()
    proc_eng.dispose()
    fin_eng.dispose()
