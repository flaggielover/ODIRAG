"""Isolated WP-ADA experiment. Never imported by the answer or ingestion path."""

from __future__ import annotations

import asyncio
from copy import copy
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Any

from app.rerank import RerankResponse
from app.retrieval.adaptive import (
    AdaptivePolicy,
    AdaptiveRetrievalConfig,
    EngineSearchBackend,
    FixedPolicy,
    RetrievalStrategy,
)
from app.retrieval.engine import RetrievalEngine
from app.retrieval.models import RetrievalHit

# A cap per channel, not per query variant. Use the same maximum rerank pool.
POOL = 60
LIMITS = (5, 10, 15)


class _BudgetedChannels(EngineSearchBackend):
    def __init__(self, engine: RetrievalEngine, fanout: int, deadline: float | None = None):
        self.deadline = deadline
        # search() takes max(configured depth, requested k). Narrow an isolated
        # engine rather than slicing after the provider has already done the work.
        self.depth = POOL // fanout
        self.calls = 0
        self.candidates = 0
        # Reconstructing the base class discards candidate checks installed on
        # the supplied engine. Keep its search semantics and request-scoped
        # dependencies, but isolate depth and never write to primary metrics.
        isolated = copy(engine)
        isolated.config = replace(engine.config, bm25_top_k=self.depth, vector_top_k=self.depth)
        isolated.recorder = None
        super().__init__(isolated)

    def check_deadline(self) -> None:
        # Synchronous analysis and fusion can finish after expiry without
        # yielding to the event loop's scheduled cancellation.
        if self.deadline is not None and asyncio.get_running_loop().time() >= self.deadline:
            raise TimeoutError

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]:
        self.check_deadline()
        if (self.calls + 1) * self.depth > POOL:
            raise ValueError("candidate budget exhausted")
        self.calls += 1
        result = await super().search(query, top_k=min(top_k, self.depth), filters=filters)
        if any(len(hits) > self.depth for hits in result.values()):
            raise ValueError("provider exceeded candidate budget")
        self.candidates += sum(map(len, result.values()))
        return result


@dataclass(frozen=True, slots=True)
class Measurement:
    strategy: str
    final_k: int
    calls: int
    candidates: int
    reranked: int
    latency_ms: float
    termination: str
    degraded: bool
    evidence_coverage: float | None
    complete: bool | None
    context_chars: int
    rerank_cost: float | None


def _policy(channels: _BudgetedChannels, adaptive: bool, ms: int) -> RetrievalStrategy:
    if not adaptive:
        return FixedPolicy(channels, top_k=POOL, candidate_k=POOL, latency_budget_ms=ms)
    return AdaptivePolicy(
        channels,
        AdaptiveRetrievalConfig.all_enabled(
            base_top_k=POOL,
            top_k_max=POOL,
            candidate_k=POOL,
            dynamic_top_k=False,
            max_backend_calls=3,
            latency_budget_ms=ms,
        ),
    )


async def _rerank(
    engine: RetrievalEngine, query: str, pool: list[RetrievalHit], k: int
) -> tuple[list[RetrievalHit], float | None]:
    provider = engine.rerank_provider
    if provider.model_name == "disabled":
        raise ValueError("rerank disabled")
    output = await provider.rerank(query, [hit.content for hit in pool], min(k, len(pool)))
    order = list(output.results) if isinstance(output, RerankResponse) else output
    ranked = RetrievalEngine._validated_rerank(pool, order)
    return (
        [h for h in ranked[:k] if h.score >= engine.config.score_threshold],
        output.cost if isinstance(output, RerankResponse) else None,
    )


def _usable(termination: dict[str, Any]) -> bool:
    # A skipped fourth call does not invalidate the first three results.
    if termination["degraded"] and termination["reason"] != "call_budget":
        return False
    return not any(termination[key] for key in ("errors", "timeouts", "overrun_calls"))


async def measure(
    engine: RetrievalEngine,
    query: str,
    required: frozenset[str],
    *,
    adaptive: bool,
    final_k: int,
    filters: dict[str, Any] | None = None,
    budget_ms: int = 400,
) -> Measurement:
    """One shadow sample. Failures remain visible and cannot count as successful trials."""
    if not required or final_k not in LIMITS or not 1 <= budget_ms <= 400:
        raise ValueError("need evidence ids, supported k and 1..400 ms")
    started = perf_counter()
    deadline = asyncio.get_running_loop().time() + budget_ms / 1000
    channels = _BudgetedChannels(engine, 3 if adaptive else 1, deadline)
    strategy = _policy(channels, adaptive, budget_ms)
    hits: list[RetrievalHit] = []
    pool: list[RetrievalHit] = []
    cost = None
    degraded = True
    scored = False
    reranked = 0
    try:
        async with asyncio.timeout_at(deadline):
            channels.check_deadline()
            plan = engine.analyzer.analyze(query, filters)
            channels.check_deadline()
            result = await strategy.retrieve(plan.normalized_query, filters=plan.applied_filters)
            termination = result.trace["termination"]
            reason = termination["reason"]
            pool = list(result.hits)
            usable = _usable(termination)
            if pool and usable:
                channels.check_deadline()
                reranked = len(pool)
                hits, cost = await _rerank(engine, plan.normalized_query, pool, final_k)
            degraded = termination["degraded"]
            scored = usable
    except TimeoutError:
        reason = "timeout"
    except Exception:
        reason = "exception"
    latency = (perf_counter() - started) * 1000
    if latency > budget_ms:
        degraded = True
        scored = False
        reason = "timeout"
    found = required.intersection(h.chunk_id for h in hits)
    return Measurement(
        strategy.name,
        final_k,
        channels.calls,
        channels.candidates,
        reranked,
        round(latency, 3),
        reason,
        degraded,
        len(found) / len(required) if scored else None,
        found == required if scored else None,
        sum(len(h.content) for h in hits),
        cost,
    )


async def compare(
    engine: RetrievalEngine,
    query: str,
    required: frozenset[str],
    *,
    filters: dict[str, Any] | None = None,
    reverse: bool = False,
) -> list[Measurement]:
    # Alternate order between trials to expose warm-cache effects.
    return [
        await measure(engine, query, required, adaptive=a, final_k=k, filters=filters)
        for k in LIMITS
        for a in (reverse, not reverse)
    ]
