import json
import re
from abc import ABC, abstractmethod
from typing import Any

import boto3

from shared.config.settings import Settings
from shared.schemas import DeterministicEvalResult, JudgeResult

JUDGE_SYSTEM_PROMPT = """You are a strict semantic QA judge for an enterprise document intelligence platform.
You receive:
1. Original document content (OCR or native text)
2. Expected ground-truth answer (optional)
3. Model extraction output

Return ONLY valid JSON matching:
{
  "score": <float between 0.0 and 1.0>,
  "correct": <boolean>,
  "issues": [<list of concise strings describing any errors, hallucinations, or omissions>],
  "reason": "<brief explanation>"
}
Penalize hallucinated values not supported by the source text, wrong domains, missing required fields, or incorrect amounts/currencies.
"""


class JudgeAdapter(ABC):
    @abstractmethod
    def judge(
        self,
        source_text: str,
        extraction: dict[str, Any],
        deterministic: DeterministicEvalResult,
        expected_fields: dict[str, Any] | None = None,
    ) -> JudgeResult:
        """Evaluate semantic correctness of extracted output."""


class BedrockJudgeAdapter(JudgeAdapter):
    """LLM-as-a-Judge backed by Claude Opus 4.8 on Amazon Bedrock."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.client = boto3.client("bedrock-runtime", region_name=settings.aws_region)

    def judge(
        self,
        source_text: str,
        extraction: dict[str, Any],
        deterministic: DeterministicEvalResult,
        expected_fields: dict[str, Any] | None = None,
    ) -> JudgeResult:
        prompt = json.dumps(
            {
                "original_document": source_text[:12000],
                "expected_answer": expected_fields,
                "model_extraction": extraction,
            },
            indent=2,
        )
        resp = self.client.converse(
            modelId=self.settings.bedrock_judge_model_id,
            system=[{"text": JUDGE_SYSTEM_PROMPT}],
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 1024, "temperature": 0.0},
        )
        text = resp["output"]["message"]["content"][0]["text"].strip()
        match = re.search(r"\{.*\}", text, re.DOTALL)
        parsed = json.loads(match.group(0) if match else text)
        return JudgeResult(
            score=max(0.0, min(1.0, float(parsed.get("score", 0.0)))),
            correct=bool(parsed.get("correct", False)),
            issues=[str(i) for i in parsed.get("issues", [])],
            reason=str(parsed.get("reason", "")),
            judge_model=self.settings.bedrock_judge_model_id,
            judge_mode="bedrock_llm",
        )


class LocalRubricJudgeAdapter(JudgeAdapter):
    """
    Deterministic multi-criterion semantic rubric judge for offline runs.
    Checks source-text grounding (anti-hallucination), required fields,
    expected-answer deltas, and confidence calibration.
    """

    def _is_grounded(self, value: Any, normalized_source: str, compact_digits: str) -> bool:
        if value is None or isinstance(value, (list, dict, bool)):
            return True
        if isinstance(value, (int, float)):
            as_int = str(int(value)) if float(value).is_integer() else str(value)
            return as_int in compact_digits or str(value) in normalized_source
        s = str(value).strip().lower()
        if not s or len(s) <= 2:
            return True
        if s in normalized_source:
            return True
        # Check token overlap for multi-word fields (addresses, vendor names, dates)
        tokens = [t for t in re.split(r"[\s,./:-]+", s) if len(t) >= 2]
        if not tokens:
            return True
        hits = sum(1 for t in tokens if t in normalized_source)
        return (hits / len(tokens)) >= 0.6

    def judge(
        self,
        source_text: str,
        extraction: dict[str, Any],
        deterministic: DeterministicEvalResult,
        expected_fields: dict[str, Any] | None = None,
    ) -> JudgeResult:
        issues: list[str] = []
        norm_source = " ".join(source_text.lower().split())
        compact_digits = re.sub(r"[,\s]", "", norm_source)
        extracted = dict(extraction.get("extracted_data") or {})

        score = 1.0

        if not deterministic.schema_valid:
            score -= 0.35
            issues.extend(deterministic.schema_errors)

        if deterministic.missing_required_fields:
            penalty = min(0.4, 0.15 * len(deterministic.missing_required_fields))
            score -= penalty
            issues.append(
                f"Missing required fields: {', '.join(deterministic.missing_required_fields)}"
            )

        # Grounding check against source document to catch hallucinations
        ungrounded: list[str] = []
        for field, val in extracted.items():
            if field in ("currency",) and val == "INR":
                continue
            if not self._is_grounded(val, norm_source, compact_digits):
                ungrounded.append(field)
        if ungrounded:
            score -= min(0.3, 0.1 * len(ungrounded))
            issues.append(f"Fields not clearly grounded in source text: {', '.join(ungrounded)}")

        # Ground-truth mismatches when running eval suite
        if deterministic.mismatched_fields:
            penalty = (1.0 - deterministic.field_accuracy) * 0.45
            score -= penalty
            for k, diff in deterministic.mismatched_fields.items():
                issues.append(
                    f"Field '{k}' mismatch (expected={diff['expected']}, actual={diff['actual']})"
                )

        # Confidence calibration sanity
        conf = float(extraction.get("confidence") or 0.0)
        if conf > 0.9 and deterministic.missing_required_fields:
            score -= 0.05
            issues.append("Overconfident score despite missing required fields.")

        final_score = round(max(0.0, min(1.0, score)), 3)
        correct = final_score >= 0.75 and deterministic.schema_valid
        reason = (
            "All schema, grounding, and field checks passed."
            if not issues
            else f"Rubric identified {len(issues)} issue(s); score={final_score:.3f}."
        )
        return JudgeResult(
            score=final_score,
            correct=correct,
            issues=issues,
            reason=reason,
            judge_model="deterministic-rubric-v1",
            judge_mode="local_rubric",
        )


def build_judge(settings: Settings) -> JudgeAdapter:
    if settings.llm_mode == "bedrock":
        return BedrockJudgeAdapter(settings)
    return LocalRubricJudgeAdapter()
