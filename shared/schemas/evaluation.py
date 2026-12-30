from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from shared.schemas.documents import Domain


class JudgeResult(BaseModel):
    score: float = Field(..., ge=0.0, le=1.0)
    correct: bool
    issues: list[str] = Field(default_factory=list)
    reason: str = ""
    judge_model: str = ""
    judge_mode: str = "local_rubric"


class DeterministicEvalResult(BaseModel):
    schema_valid: bool
    schema_errors: list[str] = Field(default_factory=list)
    classification_correct: bool | None = None
    document_type_correct: bool | None = None
    tool_selection_correct: bool | None = None
    field_accuracy: float = Field(default=1.0, ge=0.0, le=1.0)
    required_field_completeness: float = Field(default=1.0, ge=0.0, le=1.0)
    tool_argument_correctness: float = Field(default=1.0, ge=0.0, le=1.0)
    missing_required_fields: list[str] = Field(default_factory=list)
    mismatched_fields: dict[str, dict[str, Any]] = Field(default_factory=dict)


class DocumentEvaluation(BaseModel):
    document_id: str
    passed: bool
    overall_score: float = Field(..., ge=0.0, le=1.0)
    deterministic: DeterministicEvalResult
    judge: JudgeResult
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class EvalRequest(BaseModel):
    document_id: str
    source_text: str
    extraction: dict[str, Any]
    expected_domain: Domain | None = None
    expected_document_type: str | None = None
    expected_fields: dict[str, Any] | None = None
    expected_tool: str | None = None
    run_judge: bool = True


class EvalDatasetItem(BaseModel):
    document: str
    relative_path: str
    expected_domain: Domain
    expected_document_type: str
    expected_extraction_method: str
    expected_fields: dict[str, Any] = Field(default_factory=dict)
    expected_tool: str
    required_fields: list[str] = Field(default_factory=list)


class EvalSummaryMetrics(BaseModel):
    total_documents: int
    classification_accuracy: float
    document_type_accuracy: float
    field_extraction_accuracy: float
    required_field_completeness: float
    tool_selection_accuracy: float
    tool_argument_correctness: float
    schema_validity_rate: float
    average_judge_score: float
    end_to_end_success_rate: float
    extraction_method_accuracy: float


class EvalReport(BaseModel):
    run_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    llm_mode: str
    textract_mode: str
    judge_mode: str
    model_used: str
    metrics: EvalSummaryMetrics
    results: list[dict[str, Any]] = Field(default_factory=list)
