"""Adaptive retrieval (Phase 4 research prototype; off by default, not wired into chat)."""

from app.retrieval.adaptive.assembly import interleave, mmr, weighted_rrf
from app.retrieval.adaptive.controller import (
    AdaptivePolicy,
    AdaptiveRetrievalConfig,
    EngineSearchBackend,
    FixedPolicy,
    RetrievalStrategy,
    SearchBackend,
    StrategyResult,
)
from app.retrieval.adaptive.planning import decompose, gap_query, keyword_form, query_variants
from app.retrieval.adaptive.profile import QueryIntent, QueryProfile, QueryProfiler
from app.retrieval.adaptive.sufficiency import TermCoverageEstimator, key_terms

__all__ = [
    "AdaptivePolicy",
    "AdaptiveRetrievalConfig",
    "EngineSearchBackend",
    "FixedPolicy",
    "QueryIntent",
    "QueryProfile",
    "QueryProfiler",
    "RetrievalStrategy",
    "SearchBackend",
    "StrategyResult",
    "TermCoverageEstimator",
    "decompose",
    "gap_query",
    "interleave",
    "key_terms",
    "keyword_form",
    "mmr",
    "query_variants",
    "weighted_rrf",
]
