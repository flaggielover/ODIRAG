"""Unified retrieval-strategy interface, fixed control policy and adaptive policy.

``FixedPolicy`` reproduces the fixed pipeline (one search, equal-weight RRF of
the channels, fixed top-k) and is the control in every experiment.
``AdaptivePolicy`` adds, each behind its own switch in
:class:`AdaptiveRetrievalConfig` (all off by default):

decomposition    sub-queries for multi-part / comparison / listed-subject questions
multi_query      keyword and synonym variants per sub-query
adaptive_weights channel weights from the query profile (identifiers -> lexical)
diversity        MMR with a per-document cap
dynamic_top_k    k from intent and number of sub-queries, within [top_k_min, top_k_max]
iterative        gap-driven follow-up searches for sub-queries whose key terms are
                 not covered, until covered / no new evidence / budget / max rounds

Every backend call goes through one budget (``max_backend_calls`` and
``latency_budget_ms``), and the loop is bounded by ``max_rounds``, so no
configuration can loop forever. Nothing here is wired into the chat pipeline.

Budget enforcement (R8-01). Each call is awaited with ``asyncio.wait_for`` and
the *remaining* latency budget as its timeout. A call that times out or raises
is not retried; the evidence gathered by earlier calls is kept and the result is
marked ``degraded``. The timeout is cooperative: it fires at the backend's next
``await``. A backend that blocks the event loop (synchronous work inside
``async def``) cannot be interrupted, so the trace records ``budget_overrun_ms``
and ``timeout_enforcement = "cooperative"`` rather than claiming a hard limit.
Cancellation of the caller is never swallowed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Protocol

from app.retrieval.adaptive.assembly import channel_weights, interleave, mmr, weighted_rrf
from app.retrieval.adaptive.planning import decompose, gap_query, query_variants
from app.retrieval.adaptive.profile import QueryIntent, QueryProfile, QueryProfiler
from app.retrieval.adaptive.sufficiency import SufficiencyEstimate, TermCoverageEstimator
from app.retrieval.models import RetrievalHit


class SearchBackend(Protocol):
    """One retrieval call returning one ranking per channel."""

    channel_roles: Mapping[str, str]  # channel -> "lexical" | "semantic" | "other"

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]: ...


class RetrievalStrategy(Protocol):
    name: str

    async def retrieve(
        self, query: str, *, filters: dict[str, Any] | None = None
    ) -> StrategyResult: ...


@dataclass(frozen=True, slots=True)
class StrategyResult:
    strategy: str
    hits: tuple[RetrievalHit, ...]
    sufficient: bool | None
    trace: dict[str, Any]


@dataclass(frozen=True, slots=True)
class AdaptiveRetrievalConfig:
    decomposition: bool = False
    multi_query: bool = False
    adaptive_weights: bool = False
    diversity: bool = False
    dynamic_top_k: bool = False
    iterative: bool = False
    base_top_k: int = 5
    top_k_min: int = 3
    top_k_max: int = 10
    candidate_k: int = 20
    rrf_k: int = 60
    max_subqueries: int = 4
    max_variants: int = 2
    max_rounds: int = 2
    max_backend_calls: int = 8
    latency_budget_ms: float = 2000.0
    sufficiency_threshold: float = 0.6
    mmr_diversity: float = 0.3
    max_per_document: int = 2
    max_backend_errors: int = 1

    def __post_init__(self) -> None:
        if not 1 <= self.top_k_min <= self.base_top_k <= self.top_k_max <= self.candidate_k:
            raise ValueError("need 1 <= top_k_min <= base_top_k <= top_k_max <= candidate_k")
        if self.max_rounds < 1 or self.max_backend_calls < 1 or self.latency_budget_ms <= 0:
            raise ValueError("rounds, calls and latency budget must be positive")
        if self.max_subqueries < 1 or self.max_variants < 0:
            raise ValueError("max_subqueries >= 1 and max_variants >= 0 required")
        if self.max_backend_errors < 1:
            raise ValueError("max_backend_errors must be >= 1")

    @classmethod
    def all_enabled(cls, **overrides: Any) -> AdaptiveRetrievalConfig:
        flags = dict.fromkeys(
            (
                "decomposition",
                "multi_query",
                "adaptive_weights",
                "diversity",
                "dynamic_top_k",
                "iterative",
            ),
            True,
        )
        return cls(**{**flags, **overrides})


TERMINAL_FAILURES = ("call_timeout", "backend_error")
OVERRUN_TOLERANCE_MS = 5.0


@dataclass
class _Budget:
    """Call and latency budget shared by every backend call of one retrieval.

    ``failure`` is the first terminal failure (``call_timeout`` or
    ``backend_error``); ``exhausted`` reports it so no further calls are made.
    """

    max_calls: int
    latency_ms: float
    max_errors: int = 1
    started: float = field(default_factory=perf_counter)
    calls: int = 0
    timeouts: int = 0
    errors: list[str] = field(default_factory=list)
    skipped: int = 0
    skip_reason: str | None = None
    candidates: int = 0
    overruns: int = 0
    failure: str | None = None

    def elapsed_ms(self) -> float:
        return (perf_counter() - self.started) * 1000

    def remaining_s(self) -> float:
        return max(0.0, (self.latency_ms - self.elapsed_ms()) / 1000)

    def exhausted(self) -> str | None:
        if self.failure is not None:
            return self.failure
        if self.calls >= self.max_calls:
            return "call_budget"
        if self.elapsed_ms() >= self.latency_ms:
            return "latency_budget"
        return None

    async def call(
        self,
        backend: SearchBackend,
        query: str,
        *,
        top_k: int,
        filters: dict[str, Any] | None,
        log: list[dict[str, Any]],
    ) -> dict[str, list[RetrievalHit]] | None:
        """One budgeted backend call; ``None`` when skipped, timed out or failed.

        Never retries. Re-raises ``asyncio.CancelledError`` so cancelling the
        caller cancels the call in flight.
        """
        if (reason := self.exhausted()) is not None:
            self.skipped += 1
            self.skip_reason = self.skip_reason or reason
            log.append({"query": query, "skipped": reason})
            return None
        timeout_s = self.remaining_s()
        self.calls += 1
        started = perf_counter()
        entry: dict[str, Any] = {"query": query, "timeout_s": round(timeout_s, 4)}
        try:
            channels = await asyncio.wait_for(
                backend.search(query, top_k=top_k, filters=filters), timeout=timeout_s
            )
        except TimeoutError:
            self.timeouts += 1
            self.failure = self.failure or "call_timeout"
            entry["error"] = "call_timeout"
            return None
        except Exception as exc:  # any backend failure degrades the result; never retried
            self.errors.append(type(exc).__name__)
            if len(self.errors) >= self.max_errors:
                self.failure = self.failure or "backend_error"
            entry["error"] = f"backend_error:{type(exc).__name__}"
            return None
        finally:
            latency_ms = (perf_counter() - started) * 1000
            entry["latency_ms"] = round(latency_ms, 3)
            if latency_ms > timeout_s * 1000 + OVERRUN_TOLERANCE_MS:
                # The backend did not yield while blocking; the timeout could not fire.
                self.overruns += 1
                entry["overrun"] = True
            log.append(entry)
        entry["hits"] = sum(len(r) for r in channels.values())
        self.candidates += entry["hits"]
        return channels

    def termination(self, reason: str) -> dict[str, Any]:
        """Why retrieval ended: a terminal failure or skipped call outranks ``reason``."""
        elapsed = self.elapsed_ms()
        return {
            "reason": self.failure or self.skip_reason or reason,
            "backend_calls": self.calls,
            "elapsed_ms": round(elapsed, 3),
            "budget_overrun_ms": round(max(0.0, elapsed - self.latency_ms), 3),
            "timeouts": self.timeouts,
            "errors": list(self.errors),
            "skipped_calls": self.skipped,
            "overrun_calls": self.overruns,
            "degraded": bool(
                self.failure or self.skipped or self.errors or self.timeouts or self.overruns
            ),
            "timeout_enforcement": "cooperative",
            "retries": 0,
        }


class FixedPolicy:
    """Control: one search, equal-weight fusion, fixed top-k.

    The single call runs under the same latency budget and failure handling as
    the adaptive policy, so the two differ only in the strategy.
    """

    def __init__(
        self,
        backend: SearchBackend,
        *,
        top_k: int = 5,
        candidate_k: int = 20,
        latency_budget_ms: float = 2000.0,
        name: str = "fixed",
    ) -> None:
        if not 1 <= top_k <= candidate_k or latency_budget_ms <= 0:
            raise ValueError("need 1 <= top_k <= candidate_k and a positive latency budget")
        self.backend = backend
        self.top_k = top_k
        self.candidate_k = candidate_k
        self.latency_budget_ms = latency_budget_ms
        self.name = name

    async def retrieve(
        self, query: str, *, filters: dict[str, Any] | None = None
    ) -> StrategyResult:
        budget = _Budget(1, self.latency_budget_ms)
        log: list[dict[str, Any]] = []
        channels = await budget.call(
            self.backend, query, top_k=self.candidate_k, filters=filters, log=log
        )
        rankings = list(channels.values()) if channels else []
        pool = weighted_rrf([(ranking, 1.0) for ranking in rankings], limit=self.candidate_k)
        termination = budget.termination("single_call")
        return StrategyResult(
            self.name,
            tuple(pool[: self.top_k]),
            None,
            {
                "backend_calls": budget.calls,
                "top_k": self.top_k,
                "candidate_k_per_channel": self.candidate_k,
                "channel_candidates": budget.candidates,
                "pool": [hit.chunk_id for hit in pool],
                "latency_ms": termination["elapsed_ms"],
                "stop_reason": termination["reason"],
                "termination": termination,
                "searches": log,
            },
        )


class AdaptivePolicy:
    def __init__(
        self,
        backend: SearchBackend,
        config: AdaptiveRetrievalConfig | None = None,
        *,
        profiler: QueryProfiler | None = None,
        estimator: TermCoverageEstimator | None = None,
        name: str | None = None,
    ) -> None:
        self.backend = backend
        self.config = config or AdaptiveRetrievalConfig()
        self.profiler = profiler or QueryProfiler()
        self.estimator = estimator or TermCoverageEstimator(
            threshold=self.config.sufficiency_threshold
        )
        self.name = name or "adaptive"

    # ------------------------------------------------------------------ #
    def _weights(self, profile: QueryProfile) -> dict[str, float]:
        if not self.config.adaptive_weights:
            return dict.fromkeys(self.backend.channel_roles, 1.0)
        bias = 0.5 if profile.identifiers else (-0.25 if len(profile.query) >= 20 else 0.0)
        return channel_weights(self.backend.channel_roles, lexical_bias=bias)

    def _top_k(self, profile: QueryProfile, subqueries: int) -> int:
        config = self.config
        if not config.dynamic_top_k:
            return config.base_top_k
        k = config.base_top_k + 2 * (subqueries - 1)
        if profile.primary in {QueryIntent.COMPARISON, QueryIntent.ENUMERATION}:
            k += 2
        elif profile.primary is QueryIntent.FACT_LOOKUP and not profile.is_complex:
            k -= 2
        return max(config.top_k_min, min(config.top_k_max, k))

    async def _search(
        self,
        queries: Sequence[str],
        weights: Mapping[str, float],
        budget: _Budget,
        filters: dict[str, Any] | None,
        log: list[dict[str, Any]],
    ) -> list[RetrievalHit]:
        rankings: list[tuple[Sequence[RetrievalHit], float]] = []
        for query in queries:
            channels = await budget.call(
                self.backend, query, top_k=self.config.candidate_k, filters=filters, log=log
            )
            if channels is None:
                continue
            rankings.extend((ranking, weights.get(name, 1.0)) for name, ranking in channels.items())
        return weighted_rrf(rankings, rrf_k=self.config.rrf_k, limit=self.config.candidate_k)

    async def retrieve(
        self, query: str, *, filters: dict[str, Any] | None = None
    ) -> StrategyResult:
        config = self.config
        budget = _Budget(
            config.max_backend_calls, config.latency_budget_ms, config.max_backend_errors
        )
        profile = self.profiler.profile(query)
        subqueries = (
            decompose(query, profile, max_subqueries=config.max_subqueries)
            if config.decomposition and (profile.is_complex or profile.question_count > 1)
            else [query]
        )
        weights = self._weights(profile)
        log: list[dict[str, Any]] = []
        results: dict[str, list[RetrievalHit]] = {}
        for subquery in subqueries:
            variants = (
                query_variants(subquery, max_variants=config.max_variants)
                if config.multi_query
                else []
            )
            results[subquery] = await self._search(
                [subquery, *variants], weights, budget, filters, log
            )
        estimates = {sq: self.estimator.estimate(sq, hits) for sq, hits in results.items()}
        rounds, stop = 1, "single_round"
        if config.iterative:
            stop = "sufficient"
            while any(not estimate.sufficient for estimate in estimates.values()):
                if rounds >= config.max_rounds:
                    stop = "max_rounds"
                    break
                if (reason := budget.exhausted()) is not None:
                    stop = reason
                    break
                rounds += 1
                gained = 0
                for subquery, estimate in estimates.items():
                    if estimate.sufficient:
                        continue
                    follow_up = gap_query(subquery, list(estimate.missing))
                    if follow_up is None:
                        continue
                    extra = await self._search([follow_up], weights, budget, filters, log)
                    known = {hit.chunk_id for hit in results[subquery]}
                    gained += sum(1 for hit in extra if hit.chunk_id not in known)
                    results[subquery] = weighted_rrf(
                        [(results[subquery], 1.0), (extra, 1.0)],
                        rrf_k=config.rrf_k,
                        limit=config.candidate_k,
                    )
                    estimates[subquery] = self.estimator.estimate(subquery, results[subquery])
                if gained == 0:
                    stop = "no_new_evidence"
                    break
            else:
                stop = "sufficient"
        top_k = self._top_k(profile, len(subqueries))
        if len(subqueries) > 1:
            pool = interleave(list(results.values()), limit=config.candidate_k)
        else:
            pool = results[subqueries[0]]
        hits = (
            mmr(
                pool,
                k=top_k,
                diversity=config.mmr_diversity,
                max_per_document=config.max_per_document,
            )
            if config.diversity
            else pool[:top_k]
        )
        sufficient = all(estimate.sufficient for estimate in estimates.values())
        termination = budget.termination(stop)
        return StrategyResult(
            self.name,
            tuple(hits),
            sufficient,
            {
                "profile": {
                    "intents": [intent.value for intent in profile.intents],
                    "complexity": profile.complexity,
                    "cues": list(profile.cues),
                },
                "subqueries": subqueries,
                "weights": weights,
                "top_k": top_k,
                "rounds": rounds,
                "loop_stop_reason": stop,
                "stop_reason": termination["reason"],
                "termination": termination,
                "backend_calls": budget.calls,
                "candidate_k_per_channel": config.candidate_k,
                "channel_candidates": budget.candidates,
                "latency_ms": termination["elapsed_ms"],
                "sufficiency": {sq: _estimate(e) for sq, e in estimates.items()},
                "pool": [hit.chunk_id for hit in pool],
                "hit_sources": {
                    hit.chunk_id: [
                        sq
                        for sq, found in results.items()
                        if any(h.chunk_id == hit.chunk_id for h in found)
                    ]
                    for hit in hits
                },
                "searches": log,
            },
        )


def _estimate(estimate: SufficiencyEstimate) -> dict[str, Any]:
    return {
        "score": estimate.score,
        "sufficient": estimate.sufficient,
        "missing": list(estimate.missing[:10]),
    }


class EngineSearchBackend:
    """Adapter over :class:`app.retrieval.engine.RetrievalEngine` (hybrid, no rerank).

    Returns the engine's BM25 and vector rankings separately, so the adaptive
    policy can weight them. Reranking stays a separate, later stage.
    """

    channel_roles: Mapping[str, str] = {"bm25": "lexical", "vector": "semantic"}

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]:
        from app.retrieval.engine import RetrievalMode

        trace = await self.engine.search(
            query, mode=RetrievalMode.HYBRID, filters=filters, top_k=min(top_k, 200)
        )
        return {"bm25": list(trace.bm25_results), "vector": list(trace.vector_results)}
