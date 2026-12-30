"""End-to-end evaluation runner computing real metrics across all three business domains."""

import asyncio
import importlib.util
import json
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared.config import Settings  # noqa: E402
from shared.schemas import (  # noqa: E402
    EvalDatasetItem,
    EvalReport,
    EvalSummaryMetrics,
    ExtractionMethod,
    ExtractionRequest,
)
from shared.utilities import build_idempotency_key, sha256_bytes  # noqa: E402


def _load_service_module(service_dir: str, module_name: str, alias: str):
    svc_path = ROOT / "services" / service_dir
    if str(svc_path) not in sys.path:
        sys.path.insert(0, str(svc_path))
    file_path = svc_path / f"{module_name}.py"
    spec = importlib.util.spec_from_file_location(alias, file_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


async def run_evaluation(
    dataset_path: Path | None = None,
    reports_dir: Path | None = None,
    use_temp_dbs: bool = True,
) -> EvalReport:
    dataset_path = dataset_path or (ROOT / "evaluations" / "datasets" / "eval_dataset.json")
    reports_dir = reports_dir or (ROOT / "evaluations" / "reports")
    reports_dir.mkdir(parents=True, exist_ok=True)

    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    items = [EvalDatasetItem.model_validate(x) for x in raw_items]

    # Load modular service logic
    detector = _load_service_module("document-processing-service", "detector", "eval_detector")
    native = _load_service_module("document-processing-service", "native_extractor", "eval_native")
    textract_mod = _load_service_module("document-processing-service", "textract_adapter", "eval_textract")
    ext_mod = _load_service_module("extraction-service", "bedrock_adapter", "eval_extractor")
    det_mod = _load_service_module("evaluation-service", "deterministic", "eval_det")
    judge_mod = _load_service_module("evaluation-service", "judge", "eval_judge")

    tmp_ctx = tempfile.TemporaryDirectory() if use_temp_dbs else None
    base_dir = Path(tmp_ctx.name) if tmp_ctx else ROOT / ".local_cloud"

    settings = Settings(
        cloud_mode="local",
        textract_mode="mock",
        llm_mode="mock",
        local_cloud_dir=str(base_dir),
        state_database_url=f"sqlite:///{(base_dir / 'eval_state.db').as_posix()}",
        hr_database_url=f"sqlite:///{(base_dir / 'eval_hr.db').as_posix()}",
        procurement_database_url=f"sqlite:///{(base_dir / 'eval_procurement.db').as_posix()}",
        finance_database_url=f"sqlite:///{(base_dir / 'eval_finance.db').as_posix()}",
    )

    textract = textract_mod.build_textract_adapter(settings)
    extractor = ext_mod.build_extractor(settings)
    judge = judge_mod.build_judge(settings)

    # Wire MCP executor against real ASGI data product apps via httpx AsyncClient
    import httpx

    hr_mod = _load_service_module("hr-data-product", "main", "eval_hr_app")
    proc_mod = _load_service_module("procurement-data-product", "main", "eval_proc_app")
    fin_mod = _load_service_module("finance-data-product", "main", "eval_fin_app")
    mcp_exec_mod = _load_service_module("mcp-service", "executor", "eval_mcp_exec")

    # Point data product sessions to isolated eval DBs
    from shared.models import make_engine, make_session_factory

    hr_engine = make_engine(settings.hr_database_url, schema="hr")
    hr_mod.HRBase.metadata.create_all(hr_engine)
    hr_mod.SessionLocal = make_session_factory(hr_engine)

    proc_engine = make_engine(settings.procurement_database_url, schema="procurement")
    proc_mod.ProcurementBase.metadata.create_all(proc_engine)
    proc_mod.SessionLocal = make_session_factory(proc_engine)

    fin_engine = make_engine(settings.finance_database_url, schema="finance")
    fin_mod.FinanceBase.metadata.create_all(fin_engine)
    fin_mod.SessionLocal = make_session_factory(fin_engine)

    app_map = {
        "http://localhost:8011": hr_mod.app,
        "http://localhost:8012": proc_mod.app,
        "http://localhost:8013": fin_mod.app,
    }

    async def _asgi_router(request: httpx.Request) -> httpx.Response:
        origin = f"{request.url.scheme}://{request.url.host}:{request.url.port}"
        target_app = app_map[origin]
        transport = httpx.ASGITransport(app=target_app)
        async with httpx.AsyncClient(transport=transport, base_url=origin) as sub_client:
            return await sub_client.request(
                request.method,
                request.url.path,
                content=request.content,
                headers=dict(request.headers),
            )

    from shared.schemas import MCPToolRequest

    results: list[dict] = []
    class_hits = 0
    doc_type_hits = 0
    tool_hits = 0
    schema_hits = 0
    method_hits = 0
    e2e_hits = 0
    field_scores: list[float] = []
    req_scores: list[float] = []
    arg_scores: list[float] = []
    judge_scores: list[float] = []
    model_used = ""
    judge_mode = ""

    async with httpx.AsyncClient(transport=httpx.MockTransport(_asgi_router)) as client:
        mcp_exec = mcp_exec_mod.MCPToolExecutor(settings, http_client=client)

        for item in items:
            doc_path = ROOT / item.relative_path
            raw = doc_path.read_bytes()
            doc_id = f"eval-{uuid.uuid4().hex[:8]}"
            content_hash = sha256_bytes(raw)
            file_type = detector.detect_file_type(item.document)
            method, _diag = detector.select_extraction_method(
                file_type, raw, min_chars_per_page=settings.scanned_pdf_min_chars_per_page
            )

            if method == ExtractionMethod.NATIVE:
                if file_type.value == "pdf":
                    norm = native.extract_pdf_native(doc_id, "eval-bucket", item.document, raw, content_hash)
                else:
                    norm = native.extract_docx_native(doc_id, "eval-bucket", item.document, raw, content_hash)
            else:
                norm = textract.analyze(doc_id, "eval-bucket", item.document, file_type, raw, content_hash)

            extraction = extractor.extract(ExtractionRequest(**norm.model_dump(mode="json")))
            model_used = extraction.model_used

            det = det_mod.run_deterministic_eval(
                extraction.model_dump(mode="json"),
                expected_domain=item.expected_domain,
                expected_document_type=item.expected_document_type,
                expected_fields=item.expected_fields,
                expected_tool=item.expected_tool,
            )
            j_res = judge.judge(
                norm.text,
                extraction.model_dump(mode="json"),
                det,
                expected_fields=item.expected_fields,
            )
            judge_mode = j_res.judge_mode

            mcp_success = False
            mcp_record_id = None
            target_product = None
            if det.schema_valid and extraction.recommended_tool:
                mcp_resp = await mcp_exec.execute(
                    MCPToolRequest(
                        document_id=doc_id,
                        tool_name=extraction.recommended_tool,
                        arguments=extraction.tool_arguments,
                        idempotency_key=build_idempotency_key(doc_id, content_hash, scope="eval"),
                        domain=extraction.domain.value,
                        confidence=extraction.confidence,
                    )
                )
                mcp_success = mcp_resp.success
                mcp_record_id = mcp_resp.record_id
                target_product = mcp_resp.target_product

            method_ok = norm.extraction_method.value == item.expected_extraction_method
            e2e_ok = bool(
                det.classification_correct
                and det.tool_selection_correct
                and det.schema_valid
                and j_res.correct
                and mcp_success
            )

            class_hits += int(bool(det.classification_correct))
            doc_type_hits += int(bool(det.document_type_correct))
            tool_hits += int(bool(det.tool_selection_correct))
            schema_hits += int(det.schema_valid)
            method_hits += int(method_ok)
            e2e_hits += int(e2e_ok)
            field_scores.append(det.field_accuracy)
            req_scores.append(det.required_field_completeness)
            arg_scores.append(det.tool_argument_correctness)
            judge_scores.append(j_res.score)

            results.append(
                {
                    "document": item.document,
                    "expected_method": item.expected_extraction_method,
                    "actual_method": norm.extraction_method.value,
                    "expected_domain": item.expected_domain.value,
                    "actual_domain": extraction.domain.value,
                    "expected_type": item.expected_document_type,
                    "actual_type": extraction.document_type,
                    "expected_tool": item.expected_tool,
                    "actual_tool": extraction.recommended_tool,
                    "field_accuracy": det.field_accuracy,
                    "required_completeness": det.required_field_completeness,
                    "tool_arg_correctness": det.tool_argument_correctness,
                    "schema_valid": det.schema_valid,
                    "mismatched_fields": det.mismatched_fields,
                    "judge_score": j_res.score,
                    "judge_issues": j_res.issues,
                    "mcp_success": mcp_success,
                    "target_product": target_product,
                    "record_id": mcp_record_id,
                    "e2e_success": e2e_ok,
                }
            )

    n = max(1, len(items))
    metrics = EvalSummaryMetrics(
        total_documents=len(items),
        classification_accuracy=round(class_hits / n, 4),
        document_type_accuracy=round(doc_type_hits / n, 4),
        field_extraction_accuracy=round(sum(field_scores) / n, 4),
        required_field_completeness=round(sum(req_scores) / n, 4),
        tool_selection_accuracy=round(tool_hits / n, 4),
        tool_argument_correctness=round(sum(arg_scores) / n, 4),
        schema_validity_rate=round(schema_hits / n, 4),
        average_judge_score=round(sum(judge_scores) / n, 4),
        end_to_end_success_rate=round(e2e_hits / n, 4),
        extraction_method_accuracy=round(method_hits / n, 4),
    )

    report = EvalReport(
        run_id=f"eval-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}",
        llm_mode=settings.llm_mode,
        textract_mode=settings.textract_mode,
        judge_mode=judge_mode,
        model_used=model_used,
        metrics=metrics,
        results=results,
    )

    (reports_dir / "latest_report.json").write_text(
        report.model_dump_json(indent=2), encoding="utf-8"
    )

    md_lines = [
        f"# Evaluation Report — {report.run_id}",
        "",
        f"- **LLM Mode:** `{report.llm_mode}` ({report.model_used})",
        f"- **Textract Mode:** `{report.textract_mode}`",
        f"- **Judge Mode:** `{report.judge_mode}`",
        f"- **Documents Evaluated:** {metrics.total_documents}",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Classification Accuracy | {metrics.classification_accuracy * 100:.1f}% |",
        f"| Document Type Accuracy | {metrics.document_type_accuracy * 100:.1f}% |",
        f"| Extraction Method Accuracy | {metrics.extraction_method_accuracy * 100:.1f}% |",
        f"| Field Extraction Accuracy | {metrics.field_extraction_accuracy * 100:.1f}% |",
        f"| Required Field Completeness | {metrics.required_field_completeness * 100:.1f}% |",
        f"| Tool Selection Accuracy | {metrics.tool_selection_accuracy * 100:.1f}% |",
        f"| Tool Argument Correctness | {metrics.tool_argument_correctness * 100:.1f}% |",
        f"| Schema Validity Rate | {metrics.schema_validity_rate * 100:.1f}% |",
        f"| Average Judge Score | {metrics.average_judge_score * 100:.1f}% |",
        f"| End-to-End Success Rate | {metrics.end_to_end_success_rate * 100:.1f}% |",
        "",
        "## Per-Document Results",
        "",
        "| Document | Method | Domain | Tool | Field Acc | Judge | Product | E2E |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        md_lines.append(
            f"| {r['document']} | {r['actual_method']} | {r['actual_domain']} | "
            f"{r['actual_tool']} | {r['field_accuracy']*100:.0f}% | {r['judge_score']:.2f} | "
            f"{r['target_product'] or '-'} | {'PASS' if r['e2e_success'] else 'FAIL'} |"
        )

    (reports_dir / "latest_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    if tmp_ctx is not None:
        hr_engine.dispose()
        proc_engine.dispose()
        fin_engine.dispose()
        tmp_ctx.cleanup()

    return report


def main() -> None:
    report = asyncio.run(run_evaluation())
    m = report.metrics
    print("Evaluation Report")
    print("-----------------")
    print(f"Documents:                  {m.total_documents}")
    print(f"Classification Accuracy:    {m.classification_accuracy * 100:.1f}%")
    print(f"Document Type Accuracy:     {m.document_type_accuracy * 100:.1f}%")
    print(f"Extraction Method Accuracy: {m.extraction_method_accuracy * 100:.1f}%")
    print(f"Field Extraction Accuracy:  {m.field_extraction_accuracy * 100:.1f}%")
    print(f"Required Completeness:      {m.required_field_completeness * 100:.1f}%")
    print(f"Tool Selection Accuracy:    {m.tool_selection_accuracy * 100:.1f}%")
    print(f"Tool Argument Correctness:  {m.tool_argument_correctness * 100:.1f}%")
    print(f"Average Judge Score:        {m.average_judge_score:.3f}")
    print(f"End-to-End Success:         {m.end_to_end_success_rate * 100:.1f}%")
    for r in report.results:
        if r["mismatched_fields"] or r["judge_issues"]:
            print(f"  [!] {r['document']}: mismatches={r['mismatched_fields']} issues={r['judge_issues']}")


if __name__ == "__main__":
    main()
