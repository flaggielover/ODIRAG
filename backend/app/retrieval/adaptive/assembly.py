"""Fusion, diversity and multi-query evidence assembly."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from itertools import zip_longest

from app.retrieval.models import RetrievalHit


def weighted_rrf(
    rankings: Sequence[tuple[Sequence[RetrievalHit], float]],
    *,
    rrf_k: int = 60,
    limit: int | None = None,
) -> list[RetrievalHit]:
    """Reciprocal rank fusion with one weight per ranking.

    With every weight 1.0 this orders exactly like
    :func:`app.retrieval.rrf.reciprocal_rank_fusion`.
    """

    if rrf_k <= 0:
        raise ValueError("rrf_k must be positive")
    scores: dict[str, float] = defaultdict(float)
    exemplars: dict[str, RetrievalHit] = {}
    origins: dict[str, set[str]] = defaultdict(set)
    for ranking, weight in rankings:
        if weight < 0:
            raise ValueError("weights must be non-negative")
        seen: set[str] = set()
        for rank, hit in enumerate(ranking, start=1):
            if hit.chunk_id in seen:
                continue
            seen.add(hit.chunk_id)
            scores[hit.chunk_id] += weight / (rrf_k + rank)
            exemplars.setdefault(hit.chunk_id, hit)
            origins[hit.chunk_id].add(hit.source)
    ordered = sorted(scores, key=lambda chunk_id: (-scores[chunk_id], chunk_id))
    if limit is not None:
        ordered = ordered[: max(0, limit)]
    return [
        exemplars[chunk_id].with_score(scores[chunk_id], rank, "+".join(sorted(origins[chunk_id])))
        for rank, chunk_id in enumerate(ordered, start=1)
    ]


def channel_weights(roles: Mapping[str, str], *, lexical_bias: float) -> dict[str, float]:
    """Weights for channels by role: ``lexical_bias`` > 0 favours lexical channels."""

    weights = {}
    for channel, role in roles.items():
        if role == "lexical":
            weights[channel] = 1.0 + lexical_bias
        elif role == "semantic":
            weights[channel] = max(0.25, 1.0 - lexical_bias)
        else:
            weights[channel] = 1.0
    return weights


_TOKEN = re.compile(r"[一-鿿]{2}|[A-Za-z0-9]+")


def _shingles(text: str) -> frozenset[str]:
    cjk = re.sub(r"[^一-鿿A-Za-z0-9]", "", text)
    return frozenset(cjk[index : index + 2] for index in range(len(cjk) - 1))


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def mmr(
    hits: Sequence[RetrievalHit], *, k: int, diversity: float = 0.3, max_per_document: int = 2
) -> list[RetrievalHit]:
    """Maximal marginal relevance on fused rank with bigram-Jaccard redundancy.

    Relevance is 1/rank of the input order (so the fusion order is respected),
    redundancy the highest Jaccard similarity to an already selected hit; at
    most ``max_per_document`` chunks per document are kept.
    """

    if not 0 <= diversity <= 1:
        raise ValueError("diversity must be within [0, 1]")
    shingles = [_shingles(hit.content) for hit in hits]
    chosen: list[int] = []
    per_document: dict[str, int] = defaultdict(int)
    remaining = list(range(len(hits)))
    while remaining and len(chosen) < k:
        best_index, best_value = None, float("-inf")
        for index in remaining:
            if per_document[hits[index].document_id] >= max_per_document:
                continue
            relevance = 1.0 / (index + 1)
            redundancy = max((jaccard(shingles[index], shingles[j]) for j in chosen), default=0)
            value = (1 - diversity) * relevance - diversity * redundancy * relevance
            if value > best_value:
                best_index, best_value = index, value
        if best_index is None:
            break
        chosen.append(best_index)
        per_document[hits[best_index].document_id] += 1
        remaining.remove(best_index)
    return [hits[index] for index in chosen]


def interleave(rankings: Sequence[Sequence[RetrievalHit]], *, limit: int) -> list[RetrievalHit]:
    """Round-robin merge so every sub-query contributes its best evidence first."""

    merged: list[RetrievalHit] = []
    seen: set[str] = set()
    for row in zip_longest(*rankings):
        for hit in row:
            if hit is not None and hit.chunk_id not in seen:
                seen.add(hit.chunk_id)
                merged.append(hit)
    return [
        hit.with_score(hit.score, rank, hit.source)
        for rank, hit in enumerate(merged[:limit], start=1)
    ]
