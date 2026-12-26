"""No network, external embedding, runtime swap or application startup change."""

import asyncio
import json
from statistics import median
from time import perf_counter
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, event, update

from app.bm25 import BM25Index
from app.corpus import EmbeddingSpec
from app.experiments.bm25_verified_reload import verified_reload
from app.models import Chunk, Document, Source
from app.rag.timing import timing_conflict
from app.repositories.indexing import IndexRepository
from app.services.bm25 import BM25RebuildService
from tests.integration.test_notice_denial import _SOURCE, _TITLE, _build

_BUDGET = {"max_bytes": 2_000_000, "max_documents": 200, "timeout_seconds": 30}


async def test_reload_restores_denial_only_from_database(app, tmp_path):
    live = await _build(app, "complete")
    path = tmp_path / "live.json"
    live.save(path)
    raw = path.read_bytes()
    direct = BM25Index.load(path)
    assert timing_conflict([_SOURCE], direct.search(_TITLE, 5))
    async with app.state.database.session_factory() as session:
        service = BM25RebuildService(IndexRepository(session))
        service.build_index = AsyncMock(wraps=service.build_index)
        verified = await verified_reload(path, service, **_BUDGET)
        service.build_index.assert_awaited_once()
    assert verified is not direct
    assert not timing_conflict([_SOURCE], verified.search(_TITLE, 5))
    assert verified.search(_TITLE, 5) == live.search(_TITLE, 5)
    assert timing_conflict([_SOURCE], direct.search(_TITLE, 5))
    assert raw == path.read_bytes()


@pytest.mark.parametrize(
    "change",
    [
        "title",
        "source_url",
        "official_status",
        "source_id",
        "document_version",
        "chunk_index",
        "record",
        "complete_body",
        "document_id",
        "chunk_id",
        "content",
        "extra",
        "duplicate",
        "chunk_count",
        "fingerprint",
        "content_fingerprint",
        "embedding",
        "chunking_signature",
        "schema",
        "removed",
    ],
)
async def test_untrusted_snapshot_rejected(app, tmp_path, change):
    index = await _build(app, "complete")
    path = tmp_path / "live.json"
    index.save(path)
    payload = json.loads(path.read_text())
    doc = payload["documents"][0]
    if change in ("title", "source_url", "document_id", "chunk_id", "content", "extra"):
        doc[change] = "other"
    elif change in (
        "record",
        "complete_body",
        "official_status",
        "source_id",
        "document_version",
        "chunk_index",
    ):
        # A bool must not impersonate integer source 1, version 1 or index 0.
        doc["metadata"][change] = change != "chunk_index"
    elif change == "duplicate":
        payload["documents"].append(doc)
    elif change == "removed":
        payload["documents"] = []
    elif change == "schema":
        payload["schema_version"] = 1
    else:
        payload["manifest"][change] = "forged"
    path.write_text(json.dumps(payload))
    async with app.state.database.session_factory() as session:
        with pytest.raises(ValueError):
            await verified_reload(path, BM25RebuildService(IndexRepository(session)), **_BUDGET)


@pytest.mark.parametrize(
    "mutation",
    [
        update(Source).values(official_status="unknown"),
        update(Document).values(version=2),
        update(Document).values(title="新通知"),
        update(Document).values(source_url="https://example.gov/new"),
        update(Document).values(index_status="stale"),
        update(Chunk).values(content="已更正"),
        delete(Chunk),
    ],
)
async def test_valid_older_snapshot_rejected_after_database_drift(app, tmp_path, mutation):
    path = tmp_path / "before.json"
    (await _build(app, "complete")).save(path)
    assert BM25Index.load(path).document_count == 1
    async with app.state.database.session_factory() as session:
        await session.execute(mutation)
        await session.commit()
        with pytest.raises(ValueError):
            await verified_reload(path, BM25RebuildService(IndexRepository(session)), **_BUDGET)


async def test_build_space_must_match_even_if_text_is_unchanged(app, tmp_path):
    path = tmp_path / "before.json"
    (await _build(app, "complete")).save(path)
    async with app.state.database.session_factory() as session:
        service = BM25RebuildService(
            IndexRepository(session), embedding=EmbeddingSpec("offline", "v2", 3)
        )
        with pytest.raises(ValueError, match="manifest"):
            await verified_reload(path, service, **_BUDGET)


async def test_preflight_budgets_and_duplicate_json_keys_before_rebuild(app, tmp_path):
    path = tmp_path / "before.json"
    (await _build(app, "complete")).save(path)
    raw = path.read_text()
    service = AsyncMock()
    for change in (
        {"timeout_seconds": 0},
        {"timeout_seconds": float("nan")},
        {"max_bytes": 100},
        {"max_documents": True},
    ):
        with pytest.raises(ValueError):
            await verified_reload(path, service, **(_BUDGET | change))
    payload = json.loads(raw)
    payload["documents"] *= 2
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="document budget"):
        await verified_reload(path, service, **(_BUDGET | {"max_documents": 1}))
    path.write_text('{"schema_version":2,' + raw[1:])
    with pytest.raises(ValueError, match="duplicate"):
        await verified_reload(path, service, **_BUDGET)
    service.build_index.assert_not_awaited()


async def test_timeout_never_returns_untrusted_result(app, tmp_path):
    path = tmp_path / "before.json"
    (await _build(app, "complete")).save(path)
    service = AsyncMock()
    service.build_index.side_effect = asyncio.Event().wait
    with pytest.raises(TimeoutError):
        await verified_reload(path, service, **(_BUDGET | {"timeout_seconds": 0.1}))


async def test_recheck_loader_result_despite_forged_fingerprints(app, tmp_path, monkeypatch):
    path = tmp_path / "before.json"
    live = await _build(app, "complete")
    live.save(path)
    loaded = BM25Index.load(path)
    loaded._documents[0].metadata["complete_body"] = True
    monkeypatch.setattr(loaded, "retrieval_fingerprint", live.retrieval_fingerprint)
    monkeypatch.setattr(BM25Index, "load", lambda _path: loaded)
    async with app.state.database.session_factory() as session:
        with pytest.raises(ValueError, match="metadata"):
            await verified_reload(path, BM25RebuildService(IndexRepository(session)), **_BUDGET)


async def test_offline_one_read_rebuild_cost(app, tmp_path):
    path = tmp_path / "cost.json"
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="bench",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        for i in range(100):
            text = f"《南桥市渔港更新补助办法》第{i+1}条。" + "有关事项请查阅通知。" * 10
            doc = Document(
                document_id=f"doc-{i}",
                source=source,
                title=f"通知{i}",
                source_url=f"https://example.gov/{i}",
                content=text,
                final_status="approved",
                index_status="indexed",
            )
            session.add(doc)
            await session.flush()
            session.add(
                Chunk(
                    chunk_id=f"chunk-{i}",
                    document_id=doc.id,
                    chunk_index=0,
                    content=text,
                    content_hash=str(i),
                    vector_status="indexed",
                )
            )
        await session.commit()
        service = BM25RebuildService(IndexRepository(session))
        (await service.build_index()).save(path)
        times = {}
        reads = []

        def capture(*args):
            reads.append(str(args[2]))

        engine = app.state.database.async_engine.sync_engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            for kind in ("load", "rebuild", "verify"):
                runs = []
                reads.clear()
                for _ in range(5):
                    start = perf_counter()
                    if kind == "load":
                        result = await asyncio.to_thread(BM25Index.load, path)
                    elif kind == "rebuild":
                        result = await service.build_index()
                    else:
                        result = await verified_reload(path, service, **_BUDGET)
                    runs.append(round((perf_counter() - start) * 1000, 3))
                    assert result.document_count == 100
                times[kind] = (runs, median(runs))
                assert len(reads) == (0 if kind == "load" else 5)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        print("offline", engine.dialect.name, "bytes and milliseconds", path.stat().st_size, times)


async def test_unchanged_chunk_cannot_preserve_superseded_document_proof(app, tmp_path):
    # The wire format does not contain whole-body provenance. A stale stored
    # cut can still match the snapshot byte-for-byte. Only the fresh DB build
    # may determine eligibility, and it must now withhold the proof.
    path = tmp_path / "before.json"
    live = await _build(app, "complete")
    assert not timing_conflict([_SOURCE], live.search(_TITLE, 5))
    live.save(path)
    async with app.state.database.session_factory() as session:
        await session.execute(update(Document).values(content="新版正文，原消息已更正。"))
        await session.commit()
        verified = await verified_reload(
            path, BM25RebuildService(IndexRepository(session)), **_BUDGET
        )
        assert verified.retrieval_fingerprint() == live.retrieval_fingerprint()
        assert timing_conflict([_SOURCE], verified.search(_TITLE, 5))


@pytest.mark.parametrize("method", ["fingerprint", "retrieval_fingerprint"])
async def test_mismatch_even_with_identical_payload(app, tmp_path, monkeypatch, method):
    path = tmp_path / "before.json"
    (await _build(app, "complete")).save(path)
    loaded = BM25Index.load(path)
    monkeypatch.setattr(loaded, method, lambda: "different")
    monkeypatch.setattr(BM25Index, "load", lambda _path: loaded)
    async with app.state.database.session_factory() as session:
        with pytest.raises(ValueError, match="fingerprint mismatch"):
            await verified_reload(path, BM25RebuildService(IndexRepository(session)), **_BUDGET)
