"""Helpers of the offline adaptive-retrieval experiment (R8-03, R8-04)."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import itertools
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest


def _module() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[3] / "scripts" / "eval" / "adaptive_retrieval_offline.py"
    )
    spec = importlib.util.spec_from_file_location("adaptive_retrieval_offline", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EXP = _module()


@pytest.mark.parametrize(
    "text",
    [
        "第一句。第二句比较长一些；第三句！",
        "没有句号的一整段文字" * 12,
        "短。" * 60,
        "",
    ],
)
def test_passages_tile_the_text_and_never_cut_a_sentence(text: str) -> None:
    spans = EXP.passages(text, limit=20)
    assert spans[0][0] == 0 and spans[-1][1] == len(text)
    assert all(a[1] == b[0] for a, b in itertools.pairwise(spans))
    for start, end in spans:
        piece = text[start:end]
        # a passage over the limit is a single sentence
        assert len(piece) <= 20 or sum(piece.count(mark) for mark in "。；！") <= 1


def test_evidence_chunks_follow_span_offsets_and_check_quotes() -> None:
    doc = {"document_id": "d", "text": "甲条规定补贴。" * 15 + "乙条规定期限五年。", "title": ""}
    chunks = EXP.chunk([doc], "passage")
    by_doc = {"d": chunks}
    start = doc["text"].index("乙条")
    end = start + len("乙条规定期限五年")
    quote = doc["text"][start:end]
    found = EXP.evidence_chunks(
        [{"document_id": "d", "start": start, "end": end, "quote": quote}],
        {"d": doc["text"]},
        by_doc,
    )
    assert found == [chunks[-1]["chunk_id"]] and len(chunks) > 1
    hashed = {
        "document_id": "d",
        "start": start,
        "end": end,
        "quote_sha256": hashlib.sha256(quote.encode()).hexdigest(),
    }
    assert EXP.evidence_chunks([hashed], {"d": doc["text"]}, by_doc) == found
    with pytest.raises(SystemExit):
        EXP.evidence_chunks([{**hashed, "quote_sha256": "0" * 64}], {"d": doc["text"]}, by_doc)


def test_clusters_are_components_of_shared_documents_within_a_set() -> None:
    queries: list[dict[str, Any]] = [
        {"set": "a", "relevant": ["d1"], "family": "f1"},
        {"set": "a", "relevant": ["d2"], "family": "f2"},
        {"set": "a", "relevant": ["d1", "d3"], "family": "f3"},
        {"set": "a", "relevant": ["d3"], "family": "f4"},
        {"set": "a", "relevant": ["d4"], "family": "f2"},
        {"set": "b", "relevant": ["d1", "d2"], "family": "f1|f2"},
    ]
    EXP.assign_clusters(queries)
    clusters = [query["cluster"] for query in queries]
    assert clusters[0] == clusters[2] == clusters[3]  # chained through d1 and d3
    assert clusters[1] == clusters[4]  # shared family
    assert clusters[0] != clusters[1]  # the set-b query does not bridge set a
    assert clusters[5] not in clusters[:5]


def test_unpinned_inputs_are_refused_unless_allowed(tmp_path: Path) -> None:
    path = tmp_path / "items.jsonl"
    path.write_text("{}\n", "utf-8")
    with pytest.raises(SystemExit):
        EXP.check_input(path, "items", False)
    record = EXP.check_input(path, "items", True)
    assert record["pinned"] is False and record["description"] == "unpinned"


def test_text_only_corpus_needs_metadata(tmp_path: Path) -> None:
    texts = tmp_path / "texts.jsonl"
    texts.write_text(json.dumps({"document_id": "d", "text": "正文"}) + "\n", "utf-8")
    with pytest.raises(SystemExit):
        EXP.load_documents(texts, None)
    metadata = tmp_path / "meta.jsonl"
    good = hashlib.sha256("正文".encode()).hexdigest()
    metadata.write_text(
        json.dumps({"document_id": "d", "content_sha256": good, "title": "标题"}) + "\n", "utf-8"
    )
    assert EXP.load_documents(texts, metadata)[0]["title"] == "标题"
    metadata.write_text(
        json.dumps({"document_id": "d", "content_sha256": "0" * 64}) + "\n", "utf-8"
    )
    with pytest.raises(SystemExit):
        EXP.load_documents(texts, metadata)


def test_matched_control_uses_the_reference_k_and_candidate_budget() -> None:
    docs = [
        {"document_id": f"d{i}", "text": f"补贴标准第{i}条规定。", "title": "", "source_url": ""}
        for i in range(30)
    ]
    backend = EXP.LexicalBackend(EXP.chunk(docs, "document"))
    query = {
        "query_id": "q",
        "query": "补贴标准",
        "relevant": ["d1"],
        "evidence": ["d1#0"],
        "answerable": True,
    }
    reference = [{"returned": 7, "channel_candidates": 60}]
    rows = asyncio.run(
        EXP.run_matched(backend, reference, [query], match_candidates=True, name="m")
    )
    assert rows[0]["returned"] == 7 and rows[0]["backend_calls"] == 1
    assert rows[0]["pool_size"] == 30  # ceil(60 / 2 channels) per channel, fused


def test_pool_and_pack_coverage_are_separate() -> None:
    from app.retrieval.models import RetrievalHit

    query = {"relevant": ["d1", "d2"], "evidence": ["d1#0", "d2#1"], "answerable": True}
    hits = (RetrievalHit("d1#0", "d1", "x", "", "", 1.0),)
    row = EXP._metrics(query, hits, ["d1#0", "d3#0", "d2#1"])
    assert row["pool_doc_complete"] and row["pool_chunk_complete"]
    assert not row["doc_complete"] and not row["chunk_complete"]
    assert row["doc_recall"] == 0.5 and row["chunk_recall"] == 0.5


def test_literal_parts_are_not_counted_as_rewrites() -> None:
    query = "甲办法何时施行？另外，乙通知由谁印发？"
    assert EXP.literal_parts(query) == {query, "甲办法何时施行", "乙通知由谁印发"}
