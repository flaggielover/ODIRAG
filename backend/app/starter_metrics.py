"""Isolate preflight stages and account for actual HTTP attempts, including retries."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram

from app.metrics import RAG_STAGES

_active: ContextVar[StarterMetrics | None] = ContextVar("starter_metrics", default=None)


class StarterMetrics:
    def __init__(self, registry: CollectorRegistry):
        self.calls = Counter(
            "odirag_starter_remote_calls", "Remote HTTP attempts", ["operation"], registry=registry
        )
        self.tokens = Counter(
            "odirag_starter_tokens",
            "Reported token usage",
            ["operation", "kind"],
            registry=registry,
        )
        self.cost = Counter(
            "odirag_starter_cost", "Reported provider charges", ["operation"], registry=registry
        )
        self.missing = Counter(
            "odirag_starter_unreported",
            "Decoded responses missing accounting data",
            ["operation", "field"],
            registry=registry,
        )
        self.stages = Histogram(
            "odirag_starter_stage_seconds",
            "Preflight stages",
            ["stage", "outcome"],
            registry=registry,
        )
        self.checks = Counter(
            "odirag_starter_checks", "Candidate validations", ["outcome"], registry=registry
        )

    @contextmanager
    def activate(self) -> Iterator[None]:
        token = _active.set(self)
        try:
            yield
        finally:
            _active.reset(token)

    def record_provider(
        self,
        provider: str,
        operation: str,
        outcome: str,
        duration_seconds: float,
        *,
        error_category: str | None = None,
    ) -> None:
        # Logical operations include embedding cache hits. Count actual calls at transport.
        pass

    def record_rag_stage(
        self,
        stage: str,
        outcome: str,
        duration_seconds: float,
        *,
        error_category: str | None = None,
    ) -> None:
        self.stages.labels(
            stage if stage in RAG_STAGES else "other",
            outcome if outcome in {"success", "error", "refusal", "skipped"} else "other",
        ).observe(duration_seconds)


def _operation(value: str) -> str:
    return value if value in {"llm", "embedding", "rerank"} else "other"


def record_attempt(operation: str) -> None:
    if recorder := _active.get():
        recorder.calls.labels(_operation(operation)).inc()


def record_usage(operation: str, payload: Any) -> None:
    if not (recorder := _active.get()) or not isinstance(payload, Mapping):
        return
    # Reuse the adapter's normalization before structured-answer validation.
    # Invalid structured output can still carry billable usage.
    from app.llm.adapters import _extract_cost, _extract_usage

    operation = _operation(operation)
    usage = _extract_usage(payload)
    cost = _extract_cost(payload, usage)
    for key, value in usage.items():
        recorder.tokens.labels(operation, key).inc(value)
    if not usage:
        recorder.missing.labels(operation, "tokens").inc()
    if cost is None:
        recorder.missing.labels(operation, "cost").inc()
    else:
        recorder.cost.labels(operation).inc(float(cost))
