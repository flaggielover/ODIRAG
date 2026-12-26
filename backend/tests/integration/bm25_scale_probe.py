"""Offline scale experiment. Run this file explicitly with pytest -s."""

import asyncio
import gc
import json
from statistics import median
from time import perf_counter

import pytest
from sqlalchemy import event, insert, text

from app.bm25 import BM25Index
from app.experiments.bm25_verified_reload import verified_reload
from app.models import Attachment, Chunk, Document, Source
from app.repositories.indexing import IndexRepository
from app.services.bm25 import BM25RebuildService


async def populate(session, n):
    await session.execute(
        insert(Source),
        [
            dict(
                id=1,
                source_key="bench",
                name="市政府",
                domain="example.gov",
                homepage_url="https://example.gov",
                official_status="official",
            )
        ],
    )
    for start in range(1, n + 1, 500):
        docs = []
        chunks = []
        attachments = []
        for i in range(start, min(start + 500, n + 1)):
            s = (
                f"《南桥市渔港更新补助办法》第{i}条。"
                "每艘渔船补助5万元，申请截止日期为2024年3月31日。" + "有关事项请查阅通知。" * 7
            )
            docs.append(
                dict(
                    id=i,
                    document_id=f"d{i}",
                    source_id=1,
                    title=f"通知{i}",
                    source_url=f"https://example.gov/{i}",
                    content=s,
                    final_status="approved",
                    index_status="indexed",
                )
            )
            chunks.append(
                dict(
                    chunk_id=f"c{i}",
                    document_id=i,
                    chunk_index=0,
                    content=s,
                    content_hash=str(i),
                    vector_status="indexed",
                )
            )
            if i % 10 == 0:
                attachments.append(
                    dict(
                        document_id=i,
                        attachment_name="annex.pdf",
                        source_url=f"https://example.gov/{i}.pdf",
                    )
                )
        await session.execute(insert(Document), docs)
        await session.execute(insert(Chunk), chunks)
        await session.execute(insert(Attachment), attachments)
    await session.commit()


@pytest.mark.parametrize("n", [1000, 5000, 10000])
async def test_scale(app, n, tmp_path):
    async with app.state.database.session_factory() as session:
        await populate(session, n)
        engine = app.state.database.async_engine.sync_engine
        dialect = engine.dialect.name
        for table in ("chunks", "documents", "attachments", "sources"):
            await session.execute(text("ANALYZE " + table))
        repo = IndexRepository(session)
        service = BM25RebuildService(repo)
        path = tmp_path / "scale.json"
        sql = []

        def capture(conn, cursor, stmt, params, *args):
            sql.append((stmt, params))

        event.listen(engine, "before_cursor_execute", capture)
        try:
            index = await service.build_index()
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(sql) == 1
        stmt, params = sql[0]
        explain = (
            "EXPLAIN QUERY PLAN "
            if dialect == "sqlite"
            else "EXPLAIN (ANALYZE, BUFFERS, TIMING OFF) "
        )
        conn = await session.connection()
        rows = await conn.exec_driver_sql(explain + stmt, params)
        print(dialect, n, "\n".join(str(row[-1]) for row in rows), flush=True)
        index.save(path)
        expected = index.retrieval_fingerprint()
        del index
        records = await repo.list_indexed_chunks()
        assert sum(r.complete_body for r in records) == n - n // 10
        del records
        costs = {}
        for name in ("read", "load", "build", "verify"):
            runs = []
            for _ in range(3):
                gc.collect()
                t = perf_counter()
                if name == "load":
                    obj = await asyncio.to_thread(BM25Index.load, path)
                elif name == "build":
                    obj = await service.build_index()
                elif name == "verify":
                    obj = await verified_reload(
                        path, service, max_bytes=30_000_000, max_documents=n, timeout_seconds=120
                    )
                else:
                    obj = await repo.list_indexed_chunks()
                runs.append(round((perf_counter() - t) * 1000, 3))
                if name != "read":
                    assert obj.document_count == n and obj.retrieval_fingerprint() == expected
                del obj
            costs[name] = dict(ms=runs, median=median(runs))
        summary = dict(
            dialect=dialect, n=n, bytes=path.stat().st_size, fingerprint=expected, costs=costs
        )
        print(json.dumps(summary, ensure_ascii=False), flush=True)
