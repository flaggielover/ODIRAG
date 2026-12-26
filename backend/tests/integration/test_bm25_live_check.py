"""Two process lifetimes sharing one database and a deterministic vector collection."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from dataclasses import asdict

import pytest

from app.api.routes.documents import get_indexing_service
from app.models import Document, Source
from app.repositories.indexing import IndexRepository
from app.runtime import build_application_runtime
from app.services.bm25 import BM25RebuildService

QUERY = "青屿区渔船更新补助标准是多少？"


async def _publish(app, count=6):
    runtime = app.state.runtime
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="dock",
            name="合成来源",
            domain="example.invalid",
            homepage_url="https://example.invalid",
            official_status="official",
        )
        docs = [
            Document(
                document_id=f"doc-{i}",
                source=source,
                title=f"青屿区渔船更新补助办法第{i}批",
                content=f"青屿区渔船更新补助标准为每艘3万元。受理批次{i}。",
                source_url=f"https://example.invalid/{i}",
                final_status="approved",
                version=1,
            )
            for i in range(count)
        ]
        session.add_all(docs)
        await session.commit()
        service = get_indexing_service(session, app.state.settings, runtime)
        for doc in docs:
            await service.index_document(doc.id)
        writer = BM25RebuildService(
            IndexRepository(session),
            embedding=runtime.embedding_spec,
            chunking_signature=runtime.chunking_signature,
        )
        index = await writer.build_index()
    return index


async def _channels(client, headers):
    r = await client.post("/api/chat", headers=headers, json={"query": QUERY})
    r.raise_for_status()
    trace = (
        (await client.get("/api/chat/traces/" + r.json()["trace_id"], headers=headers))
        .raise_for_status()
        .json()
    )
    return tuple(len(trace[k]) for k in ("bm25_results_json", "vector_results_json"))


async def test_external_writer_does_not_refresh_existing_runtime(
    app, client, auth_headers, tmp_path
):
    runtime = app.state.runtime
    initial = runtime.bm25_index
    async with app.state.database.session_factory() as session:
        pinned = runtime.retrieval_engine(session)
        index = await _publish(app)
        source = tmp_path / "writer.json"
        index.save(source)
        path = runtime.bm25_snapshot_path
        await asyncio.to_thread(
            subprocess.run,
            [
                sys.executable,
                "-c",
                "from pathlib import Path; import sys; from app.bm25 import BM25Index;"
                "BM25Index.load(Path(sys.argv[1])).save(Path(sys.argv[2]))",
                str(source),
                str(path),
            ],
            check=True,
        )
        assert await _channels(client, auth_headers) == (0, 6)
        assert await _channels(client, auth_headers) == (0, 6)
        assert runtime.bm25_index is initial
        fresh = build_application_runtime(app.state.settings)
        try:
            assert len(fresh.bm25_index.search(QUERY, 10)) == 6
            assert fresh.bm25_index.retrieval_fingerprint() == index.retrieval_fingerprint()
        finally:
            await fresh.close()
        from app.experiments.bm25_live_check import inspect_loaded

        report = await inspect_loaded(runtime, app.state.database)
        assert report.state == "live_drift"
        assert report.disk_matches and not report.live_matches
        assert report.vector_status == "consistent"
        assert "doc-" not in json.dumps(asdict(report))
        assert runtime.bm25_index is initial
        # Test-only swap of the trusted DB build. The probe cannot perform a swap.
        runtime.bm25_index = index
        assert pinned.bm25_index is initial
        assert await _channels(client, auth_headers) == (6, 6)
        assert (await inspect_loaded(runtime, app.state.database)).state == "aligned"


@pytest.mark.parametrize(
    "change", ["title", "source", "version", "missing", "bad_json", "legacy", "count", "duplicate"]
)
async def test_disk_alone_is_not_evidence_of_current_process(app, change):
    from app.experiments.bm25_live_check import inspect_loaded

    runtime = app.state.runtime
    index = await _publish(app, 1)
    runtime.bm25_index = index
    path = runtime.bm25_snapshot_path
    index.save(path)
    data = json.loads(path.read_text())
    if change == "missing":
        path.unlink()
    elif change == "bad_json":
        path.write_text("{")
    elif change == "duplicate":
        path.write_text('{"schema_version":1,' + path.read_text()[1:])
    else:
        if change == "title":
            data["documents"][0]["title"] = "替换"
        if change == "source":
            data["documents"][0]["source_url"] = "https://example.invalid/replaced"
        if change == "version":
            data["documents"][0]["metadata"]["document_version"] += 1
        if change == "legacy":
            data["schema_version"] = 1
        if change == "count":
            data["manifest"]["chunk_count"] = True
        path.write_text(json.dumps(data))
    before = path.read_bytes() if path.exists() else None
    report = await inspect_loaded(runtime, app.state.database)
    assert report.state in {"snapshot_unavailable", "disk_drift"}
    assert runtime.bm25_index is index
    assert (path.read_bytes() if path.exists() else None) == before


@pytest.mark.parametrize("changed", ["db", "disk", "worker", "vector", "cached_metadata"])
async def test_alignment_changes_are_not_accepted(app, changed, monkeypatch):
    from sqlalchemy import update

    from app.experiments.bm25_live_check import inspect_loaded

    runtime = app.state.runtime
    runtime.bm25_index = index = await _publish(app, 1)
    index.save(runtime.bm25_snapshot_path)
    lister = runtime.vector_store.list_point_summaries
    assert (await inspect_loaded(runtime, app.state.database)).state == "aligned"

    async def during_listing():
        if changed == "db":
            async with app.state.database.session_factory() as session:
                await session.execute(update(Document).values(title="变动"))
                await session.commit()
        if changed == "worker":
            runtime.bm25_index = type(index)()
        if changed == "disk":
            index.save(runtime.bm25_snapshot_path)
        if changed == "vector":
            return []
        if changed == "cached_metadata":
            index._documents[0].metadata["city"] = "错误归属"
        return await lister()

    monkeypatch.setattr(runtime.vector_store, "list_point_summaries", during_listing)
    report = await inspect_loaded(runtime, app.state.database)
    expected = {"vector": "vector_unverified", "cached_metadata": "live_drift"}
    assert report.state == expected.get(changed, "changed_during_check")


async def test_bounded_probe_never_swaps_runtime_and_propagates_cancellation(app):
    from app.experiments.bm25_live_check import inspect_loaded

    runtime = app.state.runtime
    runtime.bm25_index = index = await _publish(app, 1)
    index.save(runtime.bm25_snapshot_path)
    async with runtime.bm25_rebuild_lock:
        report = await inspect_loaded(runtime, app.state.database, budget_s=0.01)
        assert report.state == "timeout"
        task = asyncio.create_task(inspect_loaded(runtime, app.state.database))
        await asyncio.sleep(0)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert runtime.bm25_index is index
    assert (
        await inspect_loaded(runtime, app.state.database, max_bytes=1)
    ).state == "snapshot_unavailable"
    for budget in (0, -1, True, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            await inspect_loaded(runtime, app.state.database, budget_s=budget)
    assert (await inspect_loaded(runtime, app.state.database)).state == "aligned"
