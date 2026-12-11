"""Per-request stage status and label-free failure taxonomy for chat traces.

Runtime traces have no Gold labels, so this taxonomy describes *where* a
request stopped and *why*, not whether that was correct. Label-dependent
categories (false refusal, missed refusal, retrieval miss against Gold) are
derived later by the evaluation layer from these fields plus labels.

Only code-authored identifiers are stored: stage names, reason codes,
exception class names and the coarse error category from
``app.metrics.classify_error``. Exception messages are never persisted because
provider errors can echo URLs, headers or credentials.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.metrics import classify_error


class Stage(StrEnum):
    ROUTING = "routing"
    STRUCTURED_QUERY = "structured_query"
    RETRIEVAL = "retrieval"
    RERANK = "rerank"
    EVIDENCE_GATE = "evidence_gate"
    EVIDENCE_SELECTION = "evidence_selection"
    GENERATION = "generation"
    CITATION_VALIDATION = "citation_validation"
    OUTPUT_SAFETY = "output_safety"
    ANSWER_VALIDATION = "answer_validation"
    PERSISTENCE = "persistence"


class StageStatus(StrEnum):
    OK = "ok"
    REFUSED = "refused"
    DEGRADED = "degraded"
    SKIPPED = "skipped"
    ERROR = "error"


class Outcome(StrEnum):
    ANSWERED = "answered"
    REFUSED = "refused"
    ERROR = "error"


class FailureCategory(StrEnum):
    RETRIEVAL_EMPTY = "retrieval_empty"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    MODEL_REFUSAL = "model_refusal"
    GENERATION_ERROR = "generation_error"
    CITATION_ERROR = "citation_error"
    UNSAFE_OUTPUT = "unsafe_output"
    ANSWER_VALIDATION_REJECTED = "answer_validation_rejected"
    RUNTIME_EXCEPTION = "runtime_exception"


_REFUSAL_CATEGORY_BY_STAGE: dict[Stage, FailureCategory] = {
    Stage.EVIDENCE_GATE: FailureCategory.INSUFFICIENT_EVIDENCE,
    Stage.EVIDENCE_SELECTION: FailureCategory.INSUFFICIENT_EVIDENCE,
    Stage.GENERATION: FailureCategory.MODEL_REFUSAL,
    Stage.CITATION_VALIDATION: FailureCategory.CITATION_ERROR,
    Stage.OUTPUT_SAFETY: FailureCategory.UNSAFE_OUTPUT,
    Stage.ANSWER_VALIDATION: FailureCategory.ANSWER_VALIDATION_REJECTED,
}
_MAX_REASON_CHARS = 128


@dataclass(slots=True)
class StageLog:
    """Ordered record of what each pipeline stage did for one request."""

    stages: dict[str, dict[str, Any]] = field(default_factory=dict)
    current: Stage | None = None
    terminal_stage: Stage | None = None
    terminal_reason: str | None = None
    terminal_category: FailureCategory | None = None

    def start(self, stage: Stage) -> None:
        self.current = stage

    def record(
        self,
        stage: Stage,
        status: StageStatus,
        *,
        reason: str | None = None,
        **detail: Any,
    ) -> None:
        entry: dict[str, Any] = {"status": status.value}
        if reason is not None:
            entry["reason"] = _bounded(reason)
        entry.update(detail)
        self.stages[stage.value] = entry
        if self.current is stage:
            self.current = None

    def refuse(
        self,
        stage: Stage,
        reason: str,
        *,
        category: FailureCategory | None = None,
        **detail: Any,
    ) -> None:
        self.record(stage, StageStatus.REFUSED, reason=reason, **detail)
        self.terminal_stage = stage
        self.terminal_reason = _bounded(reason)
        self.terminal_category = category or _REFUSAL_CATEGORY_BY_STAGE.get(
            stage, FailureCategory.INSUFFICIENT_EVIDENCE
        )

    def fail(self, exc: BaseException) -> None:
        stage = self.current or Stage.PERSISTENCE
        error_category = classify_error(exc)
        provider = getattr(exc, "provider", None)
        detail: dict[str, Any] = {
            "error_type": type(exc).__name__,
            "error_category": error_category,
        }
        if isinstance(provider, str) and provider:
            detail["provider"] = _bounded(provider, 64)
        self.record(stage, StageStatus.ERROR, reason=error_category, **detail)
        self.terminal_stage = stage
        self.terminal_reason = f"{type(exc).__name__}:{error_category}"[:_MAX_REASON_CHARS]
        self.terminal_category = FailureCategory.RUNTIME_EXCEPTION

    def outcome(self, *, refusal: bool, errored: bool = False) -> Outcome:
        if errored:
            return Outcome.ERROR
        return Outcome.REFUSED if refusal else Outcome.ANSWERED

    def as_dict(self) -> dict[str, Any]:
        return {name: dict(entry) for name, entry in self.stages.items()}


def _bounded(value: str, limit: int = _MAX_REASON_CHARS) -> str:
    return value[:limit]
