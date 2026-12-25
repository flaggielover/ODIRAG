"""The attachment lookup must not hold a fresh connection over a model call."""

import asyncio
from contextlib import AsyncExitStack

import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.models import Attachment, Chunk, Document, Source
from app.repositories.attachment_evidence import AttachmentEvidence
from app.retrieval import RetrievalHit
from tests.integration.test_attachment_evidence import QUERY, _seed


async def _hit(app, aid):
    async with app.state.database.session_factory() as session:
        chunk = (await session.scalars(select(Chunk).where(Chunk.attachment_id == aid))).one()
        return RetrievalHit(
            chunk.chunk_id,
            "report",
            chunk.content,
            "report",
            "https://example.gov",
            1.0,
            metadata={
                "document_version": 1,
                "attachment_id": aid,
                "page_number": 1,
                "official_status": "official",
            },
        )


async def test_standalone_reads_finish_before_parallel_reranks(app, client, auth_headers):
    await _seed(app, client, auth_headers)
    pool = app.state.database.async_engine.pool
    initial = pool.checkedout()
    async with AsyncExitStack() as stack:
        sessions = [
            await stack.enter_async_context(app.state.database.session_factory()) for _ in range(5)
        ]
        engines = [app.state.runtime.retrieval_engine(s) for s in sessions]
        reached = asyncio.Event()
        release = asyncio.Event()
        arrivals = []
        delegate = engines[0].rerank_provider

        class Pause:
            provider_name = "fixture"
            model_name = "paused"

            async def rerank(self, query, documents, top_k):
                arrivals.append(QUERY in documents)
                if len(arrivals) == 5:
                    reached.set()
                await release.wait()
                return await delegate.rerank(query, documents, top_k)

        for engine in engines:
            engine.rerank_provider = Pause()
        tasks = [asyncio.create_task(engine.search(QUERY)) for engine in engines]
        try:
            await asyncio.wait_for(reached.wait(), 5)
            assert all(arrivals)
            assert pool.checkedout() == initial
            assert not any(s.in_transaction() for s in sessions)
        finally:
            release.set()
            await asyncio.gather(*tasks)


@pytest.mark.parametrize("case", ["vector", "moved", "official"])
async def test_guard_checks_live_ownership_status_and_origin(app, client, auth_headers, case):
    _, aid = await _seed(app, client, auth_headers)
    hit = await _hit(app, aid)
    async with app.state.database.session_factory() as session:
        guard = AttachmentEvidence(session)
        assert await guard.screen([hit], [hit], []) == ([hit], [hit])
        if case == "vector":
            await session.execute(
                update(Chunk).where(Chunk.attachment_id == aid).values(vector_status="pending")
            )
        elif case == "moved":
            other = Document(
                document_id="other",
                title="other",
                source_url="https://example.gov/new",
                content="other",
            )
            session.add(other)
            await session.flush()
            await session.execute(
                update(Attachment).where(Attachment.id == aid).values(document_id=other.id)
            )
        else:
            await session.execute(
                update(Source)
                .where(Source.source_key == "fixture")
                .values(official_status="unknown")
            )
        transaction = session.get_transaction()
        assert await guard.screen([hit], [hit], []) == ([], [])
        assert transaction is not None and session.get_transaction() is transaction
        await session.rollback()
        assert await guard.screen([hit], [hit], []) == ([hit], [hit])


async def test_postgres_cancelled_check_does_not_poison_next_sample(app, client, auth_headers):
    db = app.state.database
    if db.async_engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row visibility and lock wait")
    _, aid = await _seed(app, client, auth_headers)
    hit = await _hit(app, aid)
    engine = create_async_engine(db.async_engine.url, pool_size=2, max_overflow=0)
    started = asyncio.Event()

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def observe(conn, cursor, statement, parameters, context, executemany):
        if "JOIN attachments" in statement:
            started.set()

    try:
        async with AsyncSession(engine) as session:
            guard = AttachmentEvidence(session)
            async with db.async_engine.begin() as owner:
                await owner.execute(text("LOCK TABLE attachments IN ACCESS EXCLUSIVE MODE"))
                task = asyncio.create_task(guard.screen([hit], [], []))
                try:
                    await asyncio.wait_for(started.wait(), 5)
                finally:
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
            assert not session.in_transaction()
            assert await guard.screen([hit], [], []) == ([hit], [])
            assert engine.pool.checkedout() == 0
    finally:
        await engine.dispose()
