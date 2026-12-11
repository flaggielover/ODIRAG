"""Corpus manifest, BM25 snapshot linkage and the per-request consistency monitor.

Every expected value is derived by hand from the definitions in
``app/corpus``; nothing here needs a real Qdrant (the vector side uses the
in-memory store, labelled as such).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from app.bm25 import BM25Document, BM25Index
from app.corpus import (
    ChunkEntry,
    CorpusManifest,
    EmbeddingSpec,
    IndexConsistencyMonitor,
    VectorPointSummary,
    check_consistency,
    content_sha256,
    diff_manifests,
)
from app.corpus.consistency import vector_manifest
from app.embedding import DeterministicEmbeddingProvider
from app.rerank import NoRerankProvider
from app.retrieval import RetrievalConfig, RetrievalEngine, RetrievalMode
from app.vector_store import InMemoryVectorStore, VectorPoint

SPEC = EmbeddingSpec(model="deterministic", version="v1", dimensions=8)


def entry(chunk: str, document: str = "d1", version: int = 1, text: str = "x") -> ChunkEntry:
    return ChunkEntry(chunk, document, version, content_sha256(text))


def test_content_hash_is_sha256_of_utf8_text() -> None:
    # FIPS 180-2 test vector for "abc".
    assert content_sha256("abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_manifest_is_order_independent_and_rejects_duplicate_chunks() -> None:
    first = CorpusManifest.build([entry("c2"), entry("c1")], embedding=SPEC)
    second = CorpusManifest.build([entry("c1"), entry("c2")], embedding=SPEC)
    assert [item.chunk_id for item in first.entries] == ["c1", "c2"]
    assert first.fingerprint == second.fingerprint
    with pytest.raises(ValueError, match="duplicate chunk ids"):
        CorpusManifest.build([entry("c1"), entry("c1", text="y")])


def test_fingerprint_covers_content_version_embedding_and_chunking() -> None:
    base = CorpusManifest.build([entry("c1")], embedding=SPEC, chunking_signature="k1")
    variants = [
        CorpusManifest.build([entry("c1", text="y")], embedding=SPEC, chunking_signature="k1"),
        CorpusManifest.build([entry("c1", version=2)], embedding=SPEC, chunking_signature="k1"),
        CorpusManifest.build([entry("c1", document="d2")], embedding=SPEC, chunking_signature="k1"),
        CorpusManifest.build(
            [entry("c1")],
            embedding=EmbeddingSpec("deterministic", "v2", 8),
            chunking_signature="k1",
        ),
        CorpusManifest.build([entry("c1")], embedding=SPEC, chunking_signature="k2"),
    ]
    fingerprints = {base.fingerprint, *(variant.fingerprint for variant in variants)}
    assert len(fingerprints) == 6
    # The content fingerprint ignores the embedding space and chunking.
    assert base.content_fingerprint() == variants[3].content_fingerprint()
    assert base.content_fingerprint() == variants[4].content_fingerprint()


def test_manifest_json_round_trip_and_tamper_detection() -> None:
    manifest = CorpusManifest.build(
        [entry("c1"), entry("c2", "d2")], embedding=SPEC, chunking_signature="k1"
    )
    payload = json.loads(json.dumps(manifest.to_json()))
    assert CorpusManifest.from_json(payload).fingerprint == manifest.fingerprint
    payload["entries"][0]["content_sha256"] = content_sha256("tampered")
    with pytest.raises(ValueError):
        CorpusManifest.from_json(payload)


def test_diff_classifies_added_modified_and_deleted_documents_and_chunks() -> None:
    expected = CorpusManifest.build(
        [
            entry("a1", "A"),
            entry("a2", "A"),
            entry("b1", "B", text="new"),
            entry("c1", "C"),  # not yet indexed
        ]
    )
    actual = CorpusManifest.build(
        [
            entry("a1", "A"),
            entry("a2", "A"),
            entry("b1", "B", text="old"),
            entry("z1", "Z"),  # should have been deleted
        ]
    )
    diff = diff_manifests(expected, actual)
    assert diff.added_chunks == ("c1",)
    assert diff.deleted_chunks == ("z1",)
    assert diff.modified_chunks == ("b1",)
    assert diff.added_documents == ("C",)
    assert diff.deleted_documents == ("Z",)
    assert diff.modified_documents == ("B",)
    assert not diff.empty
    assert diff_manifests(expected, expected).empty


def test_embedding_change_is_flagged_only_when_both_sides_know_it() -> None:
    known = CorpusManifest.build([entry("c1")], embedding=SPEC)
    other = CorpusManifest.build([entry("c1")], embedding=EmbeddingSpec("other", "v1", 8))
    unknown = CorpusManifest.build([entry("c1")])
    assert diff_manifests(known, other).embedding_changed
    assert not diff_manifests(known, unknown).embedding_changed
    assert diff_manifests(known, unknown).empty


def bm25_documents(*texts: str) -> list[BM25Document]:
    return [
        BM25Document(
            f"c{index}",
            "d1",
            "政策",
            text,
            "https://example.gov/p",
            {"document_version": 1},
        )
        for index, text in enumerate(texts, start=1)
    ]


def test_bm25_snapshot_v2_round_trip_keeps_manifest_linkage(tmp_path: Path) -> None:
    index = BM25Index()
    index.embedding = SPEC
    index.chunking_signature = "k1"
    index.rebuild(bm25_documents("软件企业研发补助", "申报条件"))
    path = tmp_path / "bm25.json"
    index.save(path)
    header = json.loads(path.read_text(encoding="utf-8"))["manifest"]
    restored = BM25Index.load(path)
    assert header["fingerprint"] == index.manifest().fingerprint
    assert restored.manifest().fingerprint == index.manifest().fingerprint
    assert restored.embedding == SPEC
    assert restored.content_hash("c1") == content_sha256("软件企业研发补助")
    assert restored.content_hash("missing") is None


def test_bm25_snapshot_whose_content_does_not_match_its_manifest_is_rejected(
    tmp_path: Path,
) -> None:
    index = BM25Index()
    index.rebuild(bm25_documents("原文"))
    path = tmp_path / "bm25.json"
    index.save(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["documents"][0]["content"] = "被改动的内容"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match its manifest"):
        BM25Index.load(path)


def test_schema_1_snapshot_still_loads_without_embedding_or_chunking(tmp_path: Path) -> None:
    path = tmp_path / "legacy.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "documents": [
                    {
                        "chunk_id": "c1",
                        "document_id": "d1",
                        "title": "政策",
                        "content": "旧快照",
                        "source_url": "https://example.gov/p",
                        "metadata": {},
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    restored = BM25Index.load(path)
    assert restored.document_count == 1
    assert restored.embedding is None and restored.chunking_signature is None


def test_save_keeps_previous_snapshot_and_leaves_no_temporary_files(tmp_path: Path) -> None:
    path = tmp_path / "bm25.json"
    first = BM25Index()
    first.rebuild(bm25_documents("第一版"))
    first.save(path)
    second = BM25Index()
    second.rebuild(bm25_documents("第二版"))
    second.save(path)
    assert BM25Index.load(path).content_hash("c1") == content_sha256("第二版")
    assert BM25Index.load(path.with_name("bm25.json.prev")).content_hash("c1") == (
        content_sha256("第一版")
    )
    assert sorted(item.name for item in tmp_path.iterdir()) == ["bm25.json", "bm25.json.prev"]


def test_failed_save_leaves_the_current_snapshot_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "bm25.json"
    good = BM25Index()
    good.rebuild(bm25_documents("可用版本"))
    good.save(path)
    before = path.read_bytes()

    real_replace = os.replace

    def fail_on_final_rename(source: object, target: object) -> None:
        if Path(str(target)) == path:
            raise OSError("disk full")
        real_replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", fail_on_final_rename)
    broken = BM25Index()
    broken.rebuild(bm25_documents("未写完的版本"))
    with pytest.raises(OSError, match="disk full"):
        broken.save(path)
    monkeypatch.undo()
    assert path.read_bytes() == before
    assert not [item for item in tmp_path.iterdir() if item.name.endswith(".tmp")]
    assert BM25Index.load(path).content_hash("c1") == content_sha256("可用版本")


class Hit:
    def __init__(self, chunk_id: str, **metadata: str) -> None:
        self.chunk_id = chunk_id
        self.metadata = metadata


def test_monitor_counts_missing_stale_and_foreign_embedding_hits() -> None:
    bm25 = BM25Index()
    bm25.rebuild(bm25_documents("甲", "乙"))
    monitor = IndexConsistencyMonitor(
        expected_embedding_model="deterministic", expected_embedding_version="v1"
    )
    observation = monitor.observe(
        [
            Hit("c1", content_hash=content_sha256("甲"), embedding_version="v1"),
            Hit("c2", content_hash=content_sha256("乙-已更新")),  # stale BM25 copy
            Hit("c9", content_hash=content_sha256("丙")),  # unknown to BM25
            Hit("c1", embedding_version="v0"),  # other embedding space
            Hit("c1", embedding_model="other-model"),
            Hit("c2"),  # legacy point without hashes: no evidence either way
        ],
        bm25,
    )
    assert (observation.checked, observation.missing_in_bm25) == (6, 1)
    assert (observation.content_mismatch, observation.embedding_mismatch) == (1, 2)
    assert observation.inconsistent
    assert observation.warning() == (
        "index_inconsistent:missing_in_bm25=1,content_mismatch=1,embedding_mismatch=2"
    )
    clean = monitor.observe([Hit("c1", content_hash=content_sha256("甲"))], bm25)
    assert not clean.inconsistent


async def _engine(monitor: IndexConsistencyMonitor | None, *, stale: bool) -> RetrievalEngine:
    provider = DeterministicEmbeddingProvider(dimensions=8)
    store = InMemoryVectorStore()
    text = "软件企业研发资金支持"
    await store.upsert(
        [
            VectorPoint(
                "c1",
                await provider.embed_query(text),
                "d1",
                text,
                "政策",
                "https://example.gov/p",
                {"content_hash": content_sha256(text), "embedding_version": "v1"},
            )
        ]
    )
    bm25 = BM25Index()
    bm25.rebuild(bm25_documents("旧版本内容" if stale else text))
    return RetrievalEngine(
        bm25_index=bm25,
        embedding_provider=provider,
        vector_store=store,
        rerank_provider=NoRerankProvider(),
        config=RetrievalConfig(final_top_k=3),
        consistency_monitor=monitor,
    )


async def test_retrieval_flags_a_stale_bm25_index_without_changing_results() -> None:
    monitor = IndexConsistencyMonitor(expected_embedding_version="v1")
    query = "软件企业研发资金支持"
    stale = await (await _engine(monitor, stale=True)).search(query, mode=RetrievalMode.HYBRID)
    unmonitored = await (await _engine(None, stale=True)).search(query, mode=RetrievalMode.HYBRID)
    fresh = await (await _engine(monitor, stale=False)).search(query, mode=RetrievalMode.HYBRID)
    assert "index_inconsistent:missing_in_bm25=0,content_mismatch=1,embedding_mismatch=0" in (
        stale.warnings
    )
    assert [hit.chunk_id for hit in stale.final_results] == [
        hit.chunk_id for hit in unmonitored.final_results
    ]
    assert not unmonitored.warnings
    assert not any(warning.startswith("index_inconsistent") for warning in fresh.warnings)
    bm25_only = await (await _engine(monitor, stale=True)).search(query, mode=RetrievalMode.BM25)
    assert not bm25_only.warnings  # no vector hits, nothing to compare


async def test_in_memory_vector_store_lists_point_summaries() -> None:
    store = InMemoryVectorStore()
    await store.upsert(
        [
            VectorPoint("p2", [1.0, 0.0], "d1", "b", "t", "u", {"document_version": 3}),
            VectorPoint(
                "p1",
                [0.0, 1.0],
                "d1",
                "a",
                "t",
                "u",
                {
                    "document_version": 3,
                    "content_hash": content_sha256("a"),
                    "embedding_model": "m",
                    "embedding_version": "v1",
                },
            ),
        ]
    )
    summaries = await store.list_point_summaries()
    assert summaries == [
        VectorPointSummary("p1", "d1", 3, content_sha256("a"), "m", "v1"),
        VectorPointSummary("p2", "d1", 3, None, None, None),
    ]


def test_full_check_reports_each_store_against_the_database() -> None:
    database = CorpusManifest.build(
        [entry("c1", text="甲"), entry("c2", text="乙")], embedding=SPEC
    )
    bm25 = CorpusManifest.build([entry("c1", text="甲")], embedding=SPEC)
    points = [
        VectorPointSummary("c1", "d1", 1, content_sha256("甲"), "deterministic", "v1"),
        VectorPointSummary("c2", "d1", 1, content_sha256("乙"), "deterministic", "v0"),
        VectorPointSummary("c3", "d1", 1, None, None, None),
    ]
    report = check_consistency(database, bm25=bm25, vector_points=points, expected_embedding=SPEC)
    assert not report.consistent
    assert report.database_vs_bm25 is not None
    assert report.database_vs_bm25.added_chunks == ("c2",)
    assert report.database_vs_vector is not None
    assert report.database_vs_vector.deleted_chunks == ("c3",)
    assert report.vector_points_with_other_embedding == 1
    assert report.vector_points_without_embedding_version == 1
    assert report.vector_points_without_content_hash == 1
    assert vector_manifest(points)[1] == 1
    assert json.loads(json.dumps(report.as_dict()))["consistent"] is False

    in_sync = check_consistency(
        database,
        bm25=database,
        vector_points=[
            points[0],
            VectorPointSummary("c2", "d1", 1, content_sha256("乙"), "deterministic", "v1"),
        ],
        expected_embedding=SPEC,
    )
    assert in_sync.consistent, in_sync.as_dict()


def test_full_check_without_listable_vectors_says_so() -> None:
    database = CorpusManifest.build([entry("c1")])
    report = check_consistency(database, bm25=None, vector_points=None)
    # Nothing compared: unknown, not consistent (Final Stabilization P2-04).
    assert report.status == "unknown"
    assert not report.consistent
    assert len(report.notes) == 2
