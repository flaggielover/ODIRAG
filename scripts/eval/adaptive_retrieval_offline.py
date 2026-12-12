"""Offline adaptive-retrieval experiment (Phase 4, v2): adaptive components vs fair controls.

What is real and what is not
  * Retrieval runs the production BM25 implementation (app.bm25.BM25Index, character
    tokens) plus a second lexical channel (BM25 over CJK character bigrams). No dense
    embedding model, reranker or Qdrant is available here, so there is NO semantic channel
    and NO rerank stage: the hybrid is lexical+lexical, and adaptive channel weighting
    cannot be tested as designed (lexical vs semantic). This simulates the hybrid stage only.
  * Corpus: the 91 real policy excerpts of the Phase 2 candidate corpus. ``--chunking
    document`` indexes one chunk per excerpt (the v1 setting, where document- and
    chunk-level completeness coincide); ``--chunking passage`` splits every excerpt into
    sentence-bounded passages of at most PASSAGE_CHARS characters, so chunk-level
    completeness (every evidence span's passage retrieved) differs from document-level.
  * Queries: the 61 Phase 2 candidate items (AI-authored, not independently verified) and
    COMPOUND_PAIRS rule-generated compound queries (two answerable questions about different
    documents joined with "另外"; relevance and evidence are the union by construction).
  * Hard negatives (on unless --no-distractors): a region-swapped and a year-shifted copy of
    every excerpt, never relevant. Synthetic text.
  * Everything is development data; no held-out retrieval set exists.

Fair controls (R8-03). v1 compared adaptive configurations, which return up to 10 hits after
several calls, with one fixed top-5 search. v2 adds a control matrix over final k and
per-channel candidate depth, and per-query matched controls: ``fixed_matched_k[S]`` returns as
many hits as strategy S did on that query, and ``fixed_matched_kc[S]`` additionally requests
ceil(S's total channel candidates / number of channels) candidates per channel in one call
(at least the final k, at most MAX_CANDIDATES). This is an APPROXIMATE candidate-budget match
(R8-03-R): rounding, the cap and channels that return fewer hits than requested make the
control's actual candidate count differ from S's on some queries. Every comparison against a
``fixed_matched_kc`` control reports the actual per-query differences (``candidate_budget``)
and repeats the paired test on the exactly matched queries only (``exact_budget_only``).
Paired McNemar tests are descriptive: they treat queries as independent, and compound
queries share documents (30 queries, 3 clusters).
Budget-constrained runs cap adaptive calls (1/2/4) or fix its final k (5/10).
Cost is reported as backend calls, channel candidates and latency (median/p95, this machine).

``--audit-budget RESULT.json ...`` recomputes the budget-match report and the exact-only
sensitivity analysis from already committed result files (primary condition, per-query rows)
without rerunning or rewriting them.

Pool vs pack (R8-04). ``pool_*`` metrics are measured on the fused candidate list before
truncation/MMR; ``doc_*``/``chunk_*`` on the final evidence pack. ``sufficient`` is the
term-coverage heuristic's flag and is NOT a coverage or answer-sufficiency measurement; its
agreement with completeness is reported separately. Clusters for the bootstrap are connected
components of queries that share a relevant document or a document family.

Inputs are pinned (KNOWN_INPUTS); an unknown file is refused unless --allow-unpinned, and is
then marked unpinned in the output.

Usage (repo root):
  # candidate 1.0.0 (inputs recovered from Phase 2 commit 1e341cc)
  PYTHONPATH=backend python scripts/eval/adaptive_retrieval_offline.py \
      --corpus candidate_corpus_1.0.0_documents.jsonl --items candidate_items_1.0.0.jsonl \
      --json docs/research/phase4/results/adaptive_retrieval_v2_inputs-1.0.0.json
  # candidate 1.1.0 (external corpus text + in-repo metadata on the Phase 2 branch)
  PYTHONPATH=backend python scripts/eval/adaptive_retrieval_offline.py \
      --corpus data/external/benchmark_v2/candidate_corpus_v1/texts.jsonl \
      --corpus-metadata data/evaluation/v2/candidate_corpus_v1/documents.metadata.jsonl \
      --items data/external/benchmark_v2/candidate_v1_1/items.jsonl --json ...
  (the full 1.1.0 items, built locally; the tracked Phase 2 file is a public view with the
  answer points withheld, and its hash is not pinned here)
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import platform
import random
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping
from pathlib import Path
from statistics import mean, median
from typing import Any

from rank_bm25 import BM25Okapi

from app.bm25 import BM25Document, BM25Index
from app.evaluation.statistics import cluster_bootstrap_ci, mcnemar_exact, wilson_interval
from app.retrieval.adaptive import (
    AdaptivePolicy,
    AdaptiveRetrievalConfig,
    FixedPolicy,
    RetrievalStrategy,
)
from app.retrieval.models import RetrievalHit

REPO = Path(__file__).resolve().parents[2]
EXPERIMENT_VERSION = "adaptive-retrieval-offline-v2"
SEED = 20261211
COMPOUND_PAIRS = 30
PASSAGE_CHARS = 80
MAX_CANDIDATES = 200
FLAGS = (
    "decomposition",
    "multi_query",
    "adaptive_weights",
    "diversity",
    "dynamic_top_k",
    "iterative",
)
KNOWN_INPUTS = {
    "8f6abd75a38f6aa3644295286c80081bf0d0605f4ba42c84aa1adcc774775344": (
        "corpus",
        "candidate corpus 1.0.0 documents.jsonl (text and title; Phase 2 commit 1e341cc)",
    ),
    "f363045bb4ac1bd08f859a06e744b069382c10fe33cac27b5cc50e3fa5ee0c08": (
        "corpus",
        "candidate corpus 1.1.0 external texts.jsonl (text only)",
    ),
    "d5a16aa1349657371112b17f070ded8e73d85334e06f9509c5308e162be9101f": (
        "corpus_metadata",
        "candidate corpus 1.1.0 documents.metadata.jsonl (titles, no text)",
    ),
    "cce39fd529ea8acf87015ad9b00148fdb5addcc30937dc8cb7486fe10d8584ae": (
        "items",
        "candidate items 1.0.0 (verbatim span quotes)",
    ),
    "ff9f44540d6e7f36049972d41917837196d9a1a8e0847ba4ab126051a991854f": (
        "items",
        "candidate items 1.1.0 (span quote_sha256 only)",
    ),
}


# --------------------------------------------------------------------------- #
# corpus
# --------------------------------------------------------------------------- #
_REGION_SWAP = {
    "四川": "贵州",
    "成都": "贵阳",
    "重庆": "云南",
    "贵州": "四川",
    "贵阳": "成都",
    "云南": "重庆",
    "广东": "福建",
    "广州": "福州",
    "浙江": "江苏",
    "杭州": "南京",
    "北京": "天津",
    "上海": "江苏",
    "全国": "全省",
    "国家": "省级",
}
_REGION = re.compile("|".join(sorted(_REGION_SWAP, key=len, reverse=True)))
_YEAR = re.compile(r"(?<!\d)(20[0-3]\d)(?!\d)")
_SENTENCE = re.compile(r"[^。；;！!？?\n]*(?:[。；;！!？?\n]|$)")


def distractors(documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Region-swapped and year-shifted copies of every excerpt (never relevant)."""

    changes: tuple[tuple[str, Callable[[str], str]], ...] = (
        ("region", lambda text: _REGION.sub(lambda m: _REGION_SWAP[m.group(0)], text)),
        ("year", lambda text: _YEAR.sub(lambda m: str(int(m.group(1)) - 3), text)),
    )
    copies: list[dict[str, Any]] = []
    for doc in documents:
        for kind, change in changes:
            text, title = change(doc["text"]), change(doc.get("title", ""))
            if text != doc["text"] or title != doc.get("title", ""):
                copies.append(
                    {
                        "document_id": f"distractor-{kind}-{doc['document_id']}",
                        "title": title,
                        "text": text,
                        "source_url": "",
                    }
                )
    return copies


def passages(text: str, limit: int = PASSAGE_CHARS) -> list[tuple[int, int]]:
    """Sentence-bounded ``(start, end)`` spans of at most ``limit`` characters.

    Sentences are merged greedily; a sentence longer than ``limit`` stays whole (a
    passage never cuts a sentence). The spans tile the text exactly.
    """

    spans: list[tuple[int, int]] = []
    start = end = 0
    for match in _SENTENCE.finditer(text):
        if match.start() == match.end():
            continue
        if end > start and match.end() - start > limit:
            spans.append((start, end))
            start = end
        end = match.end()
    if end > start:
        spans.append((start, end))
    return spans or [(0, len(text))]


def chunk(documents: list[dict[str, Any]], chunking: str) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for doc in documents:
        spans = [(0, len(doc["text"]))] if chunking == "document" else passages(doc["text"])
        for index, (start, end) in enumerate(spans):
            chunks.append(
                {
                    "chunk_id": f"{doc['document_id']}#{index}",
                    "document_id": doc["document_id"],
                    "title": doc.get("title", ""),
                    "text": doc["text"][start:end],
                    "start": start,
                    "end": end,
                    "source_url": doc.get("source_url", ""),
                }
            )
    return chunks


class LexicalBackend:
    """Production BM25 (character tokens) + BM25 over CJK bigrams, as two channels."""

    channel_roles: Mapping[str, str] = {"bm25": "lexical", "bm25_bigram": "phrase"}

    def __init__(self, chunks: list[dict[str, Any]]) -> None:
        self.documents = [
            BM25Document(
                chunk_id=item["chunk_id"],
                document_id=item["document_id"],
                title=item["title"],
                content=item["text"],
                source_url=item["source_url"],
                metadata={},
            )
            for item in chunks
        ]
        self.index = BM25Index()
        self.index.rebuild(self.documents)
        self.bigram = BM25Okapi([_bigrams(f"{d.title}{d.content}") for d in self.documents])

    async def search(
        self, query: str, *, top_k: int, filters: dict[str, Any] | None = None
    ) -> dict[str, list[RetrievalHit]]:
        del filters
        unigram = self.index.search(query, top_k)
        scores = self.bigram.get_scores(_bigrams(query))
        order = sorted(range(len(scores)), key=lambda i: (-scores[i], i))
        bigram = [
            RetrievalHit(
                self.documents[i].chunk_id,
                self.documents[i].document_id,
                self.documents[i].content,
                self.documents[i].title,
                self.documents[i].source_url,
                float(scores[i]),
                rank=rank,
                source="bm25_bigram",
            )
            for rank, i in enumerate(order[:top_k], start=1)
            if scores[i] > 0
        ]
        return {"bm25": unigram, "bm25_bigram": bigram}


def _bigrams(text: str) -> list[str]:
    tokens: list[str] = []
    for run in re.findall(r"[一-鿿]+", text):
        tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    tokens.extend(t.lower() for t in re.findall(r"[A-Za-z0-9]+", text))
    return tokens


# --------------------------------------------------------------------------- #
# inputs
# --------------------------------------------------------------------------- #
def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]


def check_input(path: Path, role: str, allow_unpinned: bool) -> dict[str, Any]:
    digest = _sha(path)
    known = KNOWN_INPUTS.get(digest)
    if known is not None and known[0] != role:
        raise SystemExit(f"{path} is a pinned {known[0]} file, not {role}")
    if known is None and not allow_unpinned:
        raise SystemExit(f"{path}: sha256 {digest} is not a pinned {role} input")
    return {
        "file": path.name,
        "sha256": digest,
        "pinned": known is not None,
        "description": known[1] if known else "unpinned",
    }


def load_documents(corpus: Path, metadata: Path | None) -> list[dict[str, Any]]:
    rows = _jsonl(corpus)
    if metadata is None:
        if rows and "source_url" not in rows[0]:
            raise SystemExit("a text-only corpus needs --corpus-metadata for titles")
        return rows
    meta = {row["document_id"]: row for row in _jsonl(metadata)}
    documents = []
    for row in rows:
        info = meta[row["document_id"]]
        if hashlib.sha256(row["text"].encode()).hexdigest() != info["content_sha256"]:
            raise SystemExit(f"text of {row['document_id']} does not match content_sha256")
        documents.append(
            {
                "document_id": row["document_id"],
                "text": row["text"],
                "title": info.get("title", ""),
                "source_url": info.get("source_url", ""),
            }
        )
    return documents


def evidence_chunks(
    spans: list[dict[str, Any]],
    texts: Mapping[str, str],
    chunks_by_doc: Mapping[str, list[dict[str, Any]]],
) -> list[str]:
    """Chunk ids overlapping every evidence span (after checking each span's quote)."""

    found: list[str] = []
    for span in spans:
        text = texts[span["document_id"]][span["start"] : span["end"]]
        if "quote" in span and span["quote"] != text:
            raise SystemExit(f"span quote mismatch in {span['document_id']}")
        digest = hashlib.sha256(text.encode()).hexdigest()
        if "quote_sha256" in span and digest != span["quote_sha256"]:
            raise SystemExit(f"span quote_sha256 mismatch in {span['document_id']}")
        for item in chunks_by_doc[span["document_id"]]:
            if item["start"] < span["end"] and span["start"] < item["end"]:
                found.append(item["chunk_id"])
    return list(dict.fromkeys(found))


def load_queries(
    items_path: Path,
    texts: Mapping[str, str],
    chunks_by_doc: Mapping[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    rows = _jsonl(items_path)
    queries = [
        {
            "query_id": row["item_id"],
            "query": row["question"],
            "relevant": list(row["source_document_ids"]),
            "evidence": evidence_chunks(row.get("evidence_spans") or [], texts, chunks_by_doc),
            "answerable": not row["should_refuse"],
            "set": "candidate_unanswerable" if row["should_refuse"] else "candidate_answerable",
            "type": row.get("question_type") or "unknown",
            "family": row.get("document_family") or row["source_document_ids"][0],
        }
        for row in rows
    ]
    answerable = [q for q in queries if q["answerable"] and len(q["relevant"]) == 1]
    rng = random.Random(SEED)
    compound: list[dict[str, Any]] = []
    attempts = 0
    while len(compound) < COMPOUND_PAIRS and attempts < 1000:
        attempts += 1
        first, second = rng.sample(answerable, 2)
        if first["relevant"] == second["relevant"]:
            continue
        joined = f"{first['query'].rstrip('？?')}？另外，{second['query'].rstrip('？?')}？"
        if any(item["query"] == joined for item in compound):
            continue
        compound.append(
            {
                "query_id": f"compound-{len(compound):02d}",
                "query": joined,
                "relevant": first["relevant"] + second["relevant"],
                "evidence": first["evidence"] + second["evidence"],
                "answerable": True,
                "set": "compound_generated",
                "type": "multi_part",
                "family": f"{first['family']}|{second['family']}",
                "parts": [first["query_id"], second["query_id"]],
            }
        )
    queries = queries + compound
    assign_clusters(queries)
    return queries


def assign_clusters(queries: list[dict[str, Any]]) -> None:
    """Connected components, within each query set, over shared documents and families.

    Components are formed per set (comparisons are per set), so compound queries, which
    join two answerable questions, do not merge the answerable set's components.
    """

    parent = list(range(len(queries)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    owner: dict[str, int] = {}
    for index, query in enumerate(queries):
        keys = [f"{query['set']}/doc:{doc}" for doc in query["relevant"]]
        keys += [f"{query['set']}/family:{family}" for family in query["family"].split("|")]
        for key in keys:
            if key in owner:
                parent[find(index)] = find(owner[key])
            else:
                owner[key] = index
    for index, query in enumerate(queries):
        query["cluster"] = f"component-{find(index)}"


# --------------------------------------------------------------------------- #
# strategies
# --------------------------------------------------------------------------- #
CONTROLS = {
    "fixed_k5_c20": (5, 20),
    "fixed_k10_c20": (10, 20),
    "fixed_k5_c40": (5, 40),
    "fixed_k10_c40": (10, 40),
    "fixed_k15_c40": (15, 40),
}
MATCHED_TO = ("adaptive_all", "adaptive_all-iterative", "+iterative", "+decomposition")


def strategies(backend: LexicalBackend) -> dict[str, RetrievalStrategy]:
    configured: dict[str, RetrievalStrategy] = {
        name: FixedPolicy(backend, top_k=k, candidate_k=c, name=name)
        for name, (k, c) in CONTROLS.items()
    }
    for flag in FLAGS:
        configured[f"+{flag}"] = AdaptivePolicy(
            backend, AdaptiveRetrievalConfig(**{flag: True}), name=f"+{flag}"
        )
    variants: dict[str, AdaptiveRetrievalConfig] = {
        "adaptive_all": AdaptiveRetrievalConfig.all_enabled(),
        "adaptive_all-iterative": AdaptiveRetrievalConfig.all_enabled(iterative=False),
        # budget-constrained: equal final k, or a call cap
        "adaptive_all_k5": AdaptiveRetrievalConfig.all_enabled(dynamic_top_k=False),
        "adaptive_all_k10": AdaptiveRetrievalConfig.all_enabled(dynamic_top_k=False, base_top_k=10),
        "adaptive_all_calls1": AdaptiveRetrievalConfig.all_enabled(max_backend_calls=1),
        "adaptive_all_calls2": AdaptiveRetrievalConfig.all_enabled(max_backend_calls=2),
        "adaptive_all_calls4": AdaptiveRetrievalConfig.all_enabled(max_backend_calls=4),
    }
    for name, config in variants.items():
        configured[name] = AdaptivePolicy(backend, config, name=name)
    return configured


def _metrics(
    query: dict[str, Any], hits: tuple[RetrievalHit, ...], pool: list[str]
) -> dict[str, Any]:
    docs = list(dict.fromkeys(hit.document_id for hit in hits))
    chunk_ids = {hit.chunk_id for hit in hits}
    pool_docs = {chunk_id.rsplit("#", 1)[0] for chunk_id in pool}
    relevant, evidence = set(query["relevant"]), set(query["evidence"])
    first = next((rank for rank, doc in enumerate(docs, 1) if doc in relevant), None)
    has_evidence = bool(evidence) and query["answerable"]
    return {
        "doc_recall": len(relevant & set(docs)) / len(relevant),
        "doc_complete": relevant <= set(docs),
        "chunk_recall": len(evidence & chunk_ids) / len(evidence) if has_evidence else None,
        "chunk_complete": evidence <= chunk_ids if has_evidence else None,
        "pool_doc_complete": relevant <= pool_docs,
        "pool_chunk_complete": evidence <= set(pool) if has_evidence else None,
        "pool_size": len(pool),
        "rr": 1 / first if first else 0.0,
        "returned": len(hits),
    }


_PARTS = re.compile(r"[？?；;]+")
_CONNECTOR = re.compile(r"^(?:另外|此外|还有|以及|并且|同时|那么|那|再问一下)[，,、]?")


def literal_parts(query: str) -> set[str]:
    """The query and its question parts as written; any other sub-query is a rewrite."""

    parts = {_CONNECTOR.sub("", part.strip(" ，,。")) for part in _PARTS.split(query)}
    return {query} | {part for part in parts if part}


def _row(query: dict[str, Any], result: Any) -> dict[str, Any]:
    trace = result.trace
    termination = trace.get("termination", {})
    relevant = set(query["relevant"])
    sources = trace.get("hit_sources", {})
    literal = literal_parts(query["query"])
    rewritten_only = [
        chunk_id
        for chunk_id, found_by in sources.items()
        if found_by and not set(found_by) & literal
    ]
    return {
        "query_id": query["query_id"],
        **_metrics(query, result.hits, list(trace.get("pool", []))),
        "sufficient": result.sufficient,
        "backend_calls": trace.get("backend_calls", 1),
        "channel_candidates": trace.get("channel_candidates", 0),
        "latency_ms": trace.get("latency_ms", 0.0),
        "stop_reason": trace.get("stop_reason"),
        "degraded": termination.get("degraded", False),
        "subqueries": len(trace.get("subqueries", [query["query"]])),
        "rewritten_only_hits": len(rewritten_only),
        "rewritten_only_irrelevant": sum(
            1 for chunk_id in rewritten_only if chunk_id.rsplit("#", 1)[0] not in relevant
        ),
    }


async def run(strategy: RetrievalStrategy, queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_row(query, await strategy.retrieve(query["query"])) for query in queries]


async def run_matched(
    backend: LexicalBackend,
    reference: list[dict[str, Any]],
    queries: list[dict[str, Any]],
    *,
    match_candidates: bool,
    name: str,
) -> list[dict[str, Any]]:
    rows = []
    channels = len(backend.channel_roles)
    for query, ref in zip(queries, reference, strict=True):
        top_k = max(1, ref["returned"])
        candidate_k = 20
        if match_candidates:
            candidate_k = math.ceil(ref["channel_candidates"] / channels)
        candidate_k = min(MAX_CANDIDATES, max(top_k, candidate_k))
        policy = FixedPolicy(backend, top_k=top_k, candidate_k=candidate_k, name=name)
        rows.append(_row(query, await policy.retrieve(query["query"])))
    return rows


# --------------------------------------------------------------------------- #
# summaries
# --------------------------------------------------------------------------- #
def _rounded(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in values.items()}


def _count(rows: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    scored = [row[key] for row in rows if row[key] is not None]
    if not scored:
        return None
    k = sum(scored)
    return {"k": k, "n": len(scored), "wilson95": wilson_interval(k, len(scored))}


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)]


def summarise_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "doc_complete": _count(rows, "doc_complete"),
        "chunk_complete": _count(rows, "chunk_complete"),
        "pool_doc_complete": _count(rows, "pool_doc_complete"),
        "pool_chunk_complete": _count(rows, "pool_chunk_complete"),
        "doc_recall": round(mean(row["doc_recall"] for row in rows), 4),
        "mrr": round(mean(row["rr"] for row in rows), 4),
        "returned_mean": round(mean(row["returned"] for row in rows), 2),
        "pool_size_mean": round(mean(row["pool_size"] for row in rows), 2),
        "cost": {
            "backend_calls_mean": round(mean(row["backend_calls"] for row in rows), 2),
            "channel_candidates_mean": round(mean(row["channel_candidates"] for row in rows), 1),
            "latency_ms_median": round(median(row["latency_ms"] for row in rows), 3),
            "latency_ms_p95": round(_p95([row["latency_ms"] for row in rows]), 3),
        },
        "degraded": sum(1 for row in rows if row["degraded"]),
        "rewritten_only_hits": sum(row["rewritten_only_hits"] for row in rows),
        "rewritten_only_irrelevant": sum(row["rewritten_only_irrelevant"] for row in rows),
    }
    stops: dict[str, int] = defaultdict(int)
    for row in rows:
        stops[str(row["stop_reason"])] += 1
    entry["stop_reasons"] = dict(sorted(stops.items()))
    flagged = [row for row in rows if row["sufficient"] is not None]
    if flagged:
        entry["sufficiency_vs_completeness"] = {
            level: {
                f"{'sufficient' if s else 'insufficient'}&{'complete' if c else 'incomplete'}": sum(
                    1 for row in flagged if row["sufficient"] is s and row[key] is c
                )
                for s in (True, False)
                for c in (True, False)
            }
            for level, key in (("doc", "doc_complete"), ("chunk", "chunk_complete"))
        }
    return entry


def compare(
    base: list[dict[str, Any]], new: list[dict[str, Any]], clusters: list[str], key: str
) -> dict[str, Any] | None:
    pairs = [
        (a[key], b[key], cluster)
        for a, b, cluster in zip(base, new, clusters, strict=True)
        if a[key] is not None and b[key] is not None
    ]
    if not pairs:
        return None
    only_base = sum(1 for a, b, _ in pairs if a and not b)
    only_new = sum(1 for a, b, _ in pairs if b and not a)
    interval = cluster_bootstrap_ci(
        [float(a) for a, _, _ in pairs],
        [float(b) for _, b, _ in pairs],
        [cluster for _, _, cluster in pairs],
    )
    return {
        "n": len(pairs),
        "clusters": len({cluster for _, _, cluster in pairs}),
        "only_control": only_base,
        "only_strategy": only_new,
        "mcnemar_exact_p": round(mcnemar_exact(only_base, only_new), 6),
        "difference_cluster_bootstrap95": _rounded(interval),
    }


# R8-03-R: the kc controls match the candidate budget only approximately; the per-query
# differences are reported with every such comparison.
KC_HELD_EQUAL = "final k per query; candidate budget approximately (see candidate_budget)"
MCNEMAR_NOTE = (
    "exact McNemar on per-query pairs is descriptive only: it treats queries as independent, "
    "and queries in a set share documents (see clusters)"
)


def budget_match(
    strategy_rows: list[dict[str, Any]], control_rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """Actual candidate counts of a matched control against its reference (R8-03-R).

    ``exact`` means the control's ``channel_candidates`` equals the strategy's on that query;
    every other query is listed with the difference (control minus strategy).
    """

    differences = [
        (a["query_id"], b["channel_candidates"] - a["channel_candidates"])
        for a, b in zip(strategy_rows, control_rows, strict=True)
    ]
    not_exact = [
        {
            "query_id": query_id,
            "strategy": a["channel_candidates"],
            "control": b["channel_candidates"],
            "difference": diff,
        }
        for (query_id, diff), a, b in zip(differences, strategy_rows, control_rows, strict=True)
        if diff != 0
    ]
    values = [diff for _, diff in differences]
    return {
        "match": "approximate (per-channel ceil, at least final k, at most MAX_CANDIDATES)",
        "queries": len(differences),
        "exact": len(differences) - len(not_exact),
        "not_exact": len(not_exact),
        "difference_min": min(values) if values else None,
        "difference_max": max(values) if values else None,
        "abs_difference_mean": (round(mean(abs(value) for value in values), 3) if values else None),
        "not_exact_queries": not_exact,
    }


def budget_comparison(
    strategy_rows: list[dict[str, Any]],
    control_rows: list[dict[str, Any]],
    clusters: list[str],
) -> dict[str, Any]:
    """Budget-match report plus the paired tests on exactly matched queries only."""

    report = budget_match(strategy_rows, control_rows)
    keep = [
        i
        for i, (a, b) in enumerate(zip(strategy_rows, control_rows, strict=True))
        if a["channel_candidates"] == b["channel_candidates"]
    ]
    base = [control_rows[i] for i in keep]
    new = [strategy_rows[i] for i in keep]
    kept_clusters = [clusters[i] for i in keep]
    return {
        "candidate_budget": report,
        "exact_budget_only": {
            "queries": len(keep),
            "doc_complete": compare(base, new, kept_clusters, "doc_complete"),
            "chunk_complete": compare(base, new, kept_clusters, "chunk_complete"),
        },
    }


COMPARISONS = (
    # (strategy, control, what is held equal)
    ("adaptive_all", "fixed_k5_c20", "nothing (the v1 comparison: unequal k, calls, candidates)"),
    ("adaptive_all", "fixed_k10_c40", "final k <= 10 for both; control has deeper candidates"),
    ("adaptive_all", "fixed_matched_k[adaptive_all]", "final k per query"),
    ("adaptive_all", "fixed_matched_kc[adaptive_all]", KC_HELD_EQUAL),
    (
        "adaptive_all-iterative",
        "fixed_matched_kc[adaptive_all-iterative]",
        KC_HELD_EQUAL,
    ),
    ("+iterative", "fixed_matched_kc[+iterative]", KC_HELD_EQUAL),
    ("+decomposition", "fixed_matched_kc[+decomposition]", KC_HELD_EQUAL),
    ("adaptive_all_k5", "fixed_k5_c20", "final k = 5 (adaptive makes more calls)"),
    ("adaptive_all_k10", "fixed_k10_c20", "final k = 10 (adaptive makes more calls)"),
    ("adaptive_all_calls1", "fixed_matched_k[adaptive_all]", "one backend call"),
)


def summarise(
    queries: list[dict[str, Any]], results: dict[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for set_name in sorted({query["set"] for query in queries}):
        indices = [i for i, q in enumerate(queries) if q["set"] == set_name]
        clusters = [queries[i]["cluster"] for i in indices]
        section: dict[str, Any] = {
            "queries": len(indices),
            "clusters": len(set(clusters)),
            "strategies": {
                name: summarise_rows([rows[i] for i in indices]) for name, rows in results.items()
            },
            "comparisons": [],
        }
        section["mcnemar"] = MCNEMAR_NOTE
        for strategy, control, held_equal in COMPARISONS:
            base = [results[control][i] for i in indices]
            new = [results[strategy][i] for i in indices]
            entry: dict[str, Any] = {
                "strategy": strategy,
                "control": control,
                "held_equal": held_equal,
                "doc_complete": compare(base, new, clusters, "doc_complete"),
                "chunk_complete": compare(base, new, clusters, "chunk_complete"),
            }
            if control.startswith("fixed_matched_kc["):
                entry.update(budget_comparison(new, base, clusters))
            section["comparisons"].append(entry)
        report[set_name] = section
    return report


async def run_condition(
    documents: list[dict[str, Any]],
    items: Path,
    *,
    chunking: str,
    with_distractors: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, list[dict[str, Any]]]]:
    indexed = documents + (distractors(documents) if with_distractors else [])
    chunks = chunk(indexed, chunking)
    by_doc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in chunks:
        by_doc[item["document_id"]].append(item)
    texts = {doc["document_id"]: doc["text"] for doc in documents}
    queries = load_queries(items, texts, by_doc)
    backend = LexicalBackend(chunks)
    results: dict[str, list[dict[str, Any]]] = {}
    for name, strategy in strategies(backend).items():
        results[name] = await run(strategy, queries)
    for reference in MATCHED_TO:
        for match_candidates, prefix in ((False, "fixed_matched_k"), (True, "fixed_matched_kc")):
            name = f"{prefix}[{reference}]"
            results[name] = await run_matched(
                backend, results[reference], queries, match_candidates=match_candidates, name=name
            )
    real_chunks = sum(1 for item in chunks if not item["document_id"].startswith("distractor-"))
    meta = {
        "chunking": chunking,
        "passage_chars": PASSAGE_CHARS if chunking == "passage" else None,
        "distractors": with_distractors,
        "documents": {
            "real": len(documents),
            "synthetic_distractors": len(indexed) - len(documents),
        },
        "chunks": {"real": real_chunks, "total": len(chunks)},
        "queries": {
            name: sum(1 for q in queries if q["set"] == name)
            for name in sorted({q["set"] for q in queries})
        },
    }
    return queries, {**meta, "results": summarise(queries, results)}, results


def _columnar(results: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Per-query rows as one field list plus one compact array per query."""

    fields = list(next(iter(results.values()))[0])
    return {
        "fields": fields,
        "rows": {
            name: [[row[f] for f in fields] for row in rows] for name, rows in results.items()
        },
    }


def _dump(report: dict[str, Any]) -> str:
    """Indented JSON, with each per-query row on one line."""

    def dumps(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    per_query = report["per_query_primary"]
    head = json.dumps(
        {k: v for k, v in report.items() if k != "per_query_primary"}, ensure_ascii=False, indent=1
    )
    blocks = ",\n".join(
        f"  {dumps(name)}: [\n" + ",\n".join(f"   {dumps(row)}" for row in rows) + "\n  ]"
        for name, rows in per_query["rows"].items()
    )
    section = (
        f' "per_query_primary": {{\n  "fields": {dumps(per_query["fields"])},\n'
        f'  "rows": {{\n{blocks}\n  }}\n }}'
    )
    return head[:-2] + ",\n" + section + "\n}\n"


def _subqueries(query: str) -> list[str]:
    from app.retrieval.adaptive import QueryProfiler, decompose

    profile = QueryProfiler().profile(query)
    return decompose(query, profile, max_subqueries=AdaptiveRetrievalConfig().max_subqueries)


def _lineage() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=REPO, capture_output=True, text=True, check=False
        ).stdout.strip()

    return {
        "commit": git("rev-parse", "HEAD") or None,
        "dirty": bool(git("status", "--porcelain", "--", "backend/app", "scripts/eval")),
    }


def audit_budget(path: Path) -> dict[str, Any]:
    """Budget-match report and exact-only sensitivity from a committed result file.

    Uses the per-query rows of the primary condition stored in the file; nothing is rerun and
    the file is not modified (R8-03-R; frozen results stay as written, DL-86).
    """

    raw = path.read_bytes()
    report = json.loads(raw)
    per_query = report["per_query_primary"]
    fields = per_query["fields"]
    results = {
        name: [dict(zip(fields, row, strict=True)) for row in rows]
        for name, rows in per_query["rows"].items()
    }
    queries = report["query_meta"]
    recorded = report["conditions"][report["primary_condition"]]["results"]
    sets: dict[str, Any] = {}
    for set_name in sorted({query["set"] for query in queries}):
        indices = [i for i, q in enumerate(queries) if q["set"] == set_name]
        clusters = [queries[i]["cluster"] for i in indices]
        comparisons = []
        for strategy, control, _ in COMPARISONS:
            if not control.startswith("fixed_matched_kc["):
                continue
            base = [results[control][i] for i in indices]
            new = [results[strategy][i] for i in indices]
            as_recorded = next(
                c
                for c in recorded[set_name]["comparisons"]
                if c["strategy"] == strategy and c["control"] == control
            )
            comparisons.append(
                {
                    "strategy": strategy,
                    "control": control,
                    "held_equal": KC_HELD_EQUAL,
                    "held_equal_as_recorded": as_recorded["held_equal"],
                    "all_queries": {
                        "doc_complete": compare(base, new, clusters, "doc_complete"),
                        "chunk_complete": compare(base, new, clusters, "chunk_complete"),
                    },
                    **budget_comparison(new, base, clusters),
                }
            )
        sets[set_name] = {
            "queries": len(indices),
            "clusters": len(set(clusters)),
            "comparisons": comparisons,
        }
    return {
        "source": {
            "file": path.name,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "experiment": report["experiment"],
            "lineage": report["lineage"],
            "condition": report["primary_condition"],
        },
        "mcnemar": MCNEMAR_NOTE,
        "sets": sets,
    }


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--audit-budget":
        audit = argparse.ArgumentParser(description="R8-03-R budget-match audit")
        audit.add_argument("--audit-budget", type=Path, nargs="+", required=True)
        audit.add_argument("--json", type=Path)
        args = audit.parse_args()
        output = {
            "audit": "adaptive-retrieval-budget-match-v1",
            "files": [audit_budget(path) for path in args.audit_budget],
        }
        text = json.dumps(output, ensure_ascii=False, indent=1) + "\n"
        if args.json:
            args.json.write_text(text, "utf-8")
        else:
            print(text, end="")
        return 0
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--corpus-metadata", type=Path)
    parser.add_argument("--items", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--allow-unpinned", action="store_true")
    arguments = parser.parse_args()
    inputs = {
        "corpus": check_input(arguments.corpus, "corpus", arguments.allow_unpinned),
        "items": check_input(arguments.items, "items", arguments.allow_unpinned),
        "compound_seed": SEED,
    }
    if arguments.corpus_metadata:
        inputs["corpus_metadata"] = check_input(
            arguments.corpus_metadata, "corpus_metadata", arguments.allow_unpinned
        )
    documents = load_documents(arguments.corpus, arguments.corpus_metadata)
    conditions: dict[str, Any] = {}
    primary_rows: dict[str, list[dict[str, Any]]] = {}
    primary_subqueries: dict[str, list[str]] = {}
    query_meta: list[dict[str, Any]] = []
    for chunking in ("passage", "document"):
        for with_distractors in (True, False):
            key = f"{chunking}/{'distractors' if with_distractors else 'no_distractors'}"
            queries, summary, rows = asyncio.run(
                run_condition(
                    documents,
                    arguments.items,
                    chunking=chunking,
                    with_distractors=with_distractors,
                )
            )
            conditions[key] = summary
            if key == "passage/distractors":
                primary_rows, query_meta = rows, queries
                primary_subqueries = {
                    query["query_id"]: _subqueries(query["query"])
                    for query in queries
                    if query["set"] == "compound_generated"
                }
    report = {
        "experiment": EXPERIMENT_VERSION,
        "lineage": _lineage(),
        "python": platform.python_version(),
        "simulation": (
            "lexical+lexical hybrid; no dense model, reranker or Qdrant; development data only"
        ),
        "inputs": inputs,
        "primary_condition": "passage/distractors",
        "conditions": conditions,
        "per_query_primary": _columnar(primary_rows),
        "compound_subqueries_adaptive_all": primary_subqueries,
        "query_meta": query_meta,
    }
    for key, condition in conditions.items():
        print(f"#### {key}  chunks {condition['chunks']}")
        for set_name, section in condition["results"].items():
            print(f"== {set_name} ({section['queries']} queries, {section['clusters']} clusters)")
            for name, entry in section["strategies"].items():
                doc, chunk_c = entry["doc_complete"], entry["chunk_complete"]
                pool = entry["pool_doc_complete"]
                print(
                    f"  {name:42s} doc {doc['k']}/{doc['n']}"
                    + (f" chunk {chunk_c['k']}/{chunk_c['n']}" if chunk_c else "")
                    + f" pool {pool['k']}/{pool['n']} k {entry['returned_mean']:.1f}"
                    f" calls {entry['cost']['backend_calls_mean']:.2f}"
                    f" cand {entry['cost']['channel_candidates_mean']:.0f}"
                )
    if arguments.json:
        arguments.json.parent.mkdir(parents=True, exist_ok=True)
        arguments.json.write_text(_dump(report), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
