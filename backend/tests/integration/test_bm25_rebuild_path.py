"""The in-process BM25 rebuild path: column-only read, off-loop build, serialised swaps."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import event

from app.bm25 import BM25Index
from app.models import Chunk, Document, Source
from app.repositories.indexing import IndexedChunkRecord, IndexRepository
from app.services import bm25 as bm25_service
from app.services.document_index import rebuild_runtime_bm25


async def test_indexed_chunk_read_selects_no_document_bodies(app: FastAPI) -> None:
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="s", name="来源", domain="example.invalid", homepage_url="https://e.invalid/"
        )
        session.add(source)
        await session.flush()
        document = Document(
            document_id="doc-1",
            title="通知",
            source_url="https://example.invalid/1",
            source_id=source.id,
            content="正文" * 5000,
            raw_content="<html>原文</html>" * 5000,
            final_status="approved",
            index_status="indexed",
            region="四川",
            version=3,
        )
        session.add(document)
        await session.flush()
        for index in range(2):
            session.add(
                Chunk(
                    chunk_id=f"doc-1-{index}",
                    document_id=document.id,
                    chunk_index=index,
                    content=f"第{index}段",
                    content_hash=f"h{index}",
                    vector_status="indexed",
                    section_title="第一章",
                    page_number=index + 1,
                )
            )
        await session.commit()

        statements: list[str] = []

        def capture(*args: Any) -> None:
            statements.append(str(args[2]))

        engine = app.state.database.async_engine.sync_engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            records = await IndexRepository(session).list_indexed_chunks()
        finally:
            event.remove(engine, "before_cursor_execute", capture)

    select_sql = next(s for s in statements if "FROM chunks" in s).split("FROM")[0]
    assert "raw_content" not in select_sql
    assert "documents.content" not in select_sql
    assert records == [
        IndexedChunkRecord(
            chunk_id=f"doc-1-{index}",
            document_id="doc-1",
            title="通知",
            content=f"第{index}段",
            source_url="https://example.invalid/1",
            source_id=records[0].source_id,
            source_name="来源",
            official_status=records[0].official_status,
            region="四川",
            city=None,
            document_type=None,
            issuing_authority=None,
            document_number=None,
            publish_date=None,
            document_version=3,
            chunk_index=index,
            section_path=None,
            section_title="第一章",
            page_number=index + 1,
        )
        for index in range(2)
    ]
    assert records[0].source_id is not None


def _record(chunk_id: str, content: str) -> IndexedChunkRecord:
    return IndexedChunkRecord(
        chunk_id=chunk_id,
        document_id="d",
        title="",
        content=content,
        source_url="https://example.invalid/",
        source_id=None,
        source_name=None,
        official_status=None,
        region=None,
        city=None,
        document_type=None,
        issuing_authority=None,
        document_number=None,
        publish_date=None,
        document_version=1,
        section_path=None,
        section_title=None,
        page_number=None,
    )


class SnapshotRepository:
    """Returns whatever the 'database' holds at the moment it is read."""

    def __init__(self, database: dict[str, list[IndexedChunkRecord]]) -> None:
        self.database = database

    async def list_indexed_chunks(self) -> list[IndexedChunkRecord]:
        return list(self.database["chunks"])


def _runtime(tmp_path: Path) -> SimpleNamespace:
    return SimpleNamespace(
        bm25_index=BM25Index(),
        embedding_spec=None,
        chunking_signature=None,
        bm25_snapshot_path=tmp_path / "bm25.json",
        bm25_rebuild_lock=asyncio.Lock(),
    )


async def test_index_is_built_off_the_event_loop_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []
    original = BM25Index.rebuild

    def recording(self: BM25Index, documents: Any) -> None:
        threads.append(threading.current_thread())
        original(self, documents)

    monkeypatch.setattr(BM25Index, "rebuild", recording)
    runtime = _runtime(tmp_path)
    await rebuild_runtime_bm25(
        SnapshotRepository({"chunks": [_record("c1", "社保")]}),  # type: ignore[arg-type]
        runtime,  # type: ignore[arg-type]
    )
    assert threads and threads[0] is not threading.main_thread()
    assert runtime.bm25_index.document_count == 1


async def test_a_slow_earlier_rebuild_never_replaces_a_newer_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = {"chunks": [_record("old", "旧内容")]}
    repository = SnapshotRepository(database)
    runtime = _runtime(tmp_path)
    original = bm25_service.BM25RebuildService._build
    calls = 0

    def slow_first(self: Any, records: list[IndexedChunkRecord]) -> BM25Index:
        nonlocal calls
        calls += 1
        if calls == 1:
            time.sleep(0.3)  # the earlier rebuild finishes building last
        return original(self, records)

    monkeypatch.setattr(bm25_service.BM25RebuildService, "_build", slow_first)

    first = asyncio.create_task(rebuild_runtime_bm25(repository, runtime))  # type: ignore[arg-type]
    await asyncio.sleep(0.05)  # first has read the old state and is building
    database["chunks"] = [_record("new", "新内容")]
    await rebuild_runtime_bm25(repository, runtime)  # type: ignore[arg-type]
    await first

    served = [hit.chunk_id for hit in runtime.bm25_index.search("新内容 旧内容", 5)]
    persisted = [
        hit.chunk_id
        for hit in BM25Index.load(runtime.bm25_snapshot_path).search("新内容 旧内容", 5)
    ]
    assert served == ["new"]
    assert persisted == ["new"]
