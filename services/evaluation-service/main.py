from contextlib import asynccontextmanager

from deterministic import run_deterministic_eval
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from judge import build_judge

from shared.config import get_settings
from shared.logging import get_logger, log_event
from shared.schemas import DocumentEvaluation, EvalRequest, JudgeResult

SERVICE_NAME = "evaluation-service"

settings = get_settings()
logger = get_logger(SERVICE_NAME, settings.log_level)
judge = build_judge(settings)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    log_event(logger, SERVICE_NAME, "Evaluation service started", extra={"llm_mode": settings.llm_mode})
    yield


app = FastAPI(title="DocAgent Evaluation Service", version="0.1.0", lifespan=lifespan)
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
        "llm_mode": settings.llm_mode,
        "judge_model": (
            settings.bedrock_judge_model_id
            if settings.llm_mode == "bedrock"
            else "deterministic-rubric-v1"
        ),
    }


@app.post("/evaluate", response_model=DocumentEvaluation)
def evaluate_extraction(req: EvalRequest) -> DocumentEvaluation:
    det = run_deterministic_eval(
        req.extraction,
        expected_domain=req.expected_domain,
        expected_document_type=req.expected_document_type,
        expected_fields=req.expected_fields,
        expected_tool=req.expected_tool,
    )

    if req.run_judge:
        judge_result = judge.judge(
            req.source_text,
            req.extraction,
            det,
            expected_fields=req.expected_fields,
        )
    else:
        judge_result = JudgeResult(
            score=det.field_accuracy,
            correct=det.schema_valid,
            issues=[],
            reason="Judge skipped.",
            judge_model="skipped",
            judge_mode="skipped",
        )

    confidence = float(req.extraction.get("confidence") or 0.0)
    overall_score = round(
        0.5 * (det.field_accuracy if req.expected_fields else det.required_field_completeness)
        + 0.35 * judge_result.score
        + 0.15 * (1.0 if det.schema_valid else 0.0),
        3,
    )
    passed = (
        det.schema_valid
        and confidence >= settings.eval_min_confidence
        and judge_result.correct
    )

    log_event(
        logger,
        SERVICE_NAME,
        "Document extraction evaluated",
        document_id=req.document_id,
        evaluation_score=overall_score,
        status="PASSED" if passed else "FAILED",
        extra={
            "schema_valid": det.schema_valid,
            "judge_score": judge_result.score,
            "judge_mode": judge_result.judge_mode,
        },
    )
    return DocumentEvaluation(
        document_id=req.document_id,
        passed=passed,
        overall_score=overall_score,
        deterministic=det,
        judge=judge_result,
    )
