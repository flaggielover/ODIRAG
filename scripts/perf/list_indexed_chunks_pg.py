"""IndexRepository.list_indexed_chunks on a real PostgreSQL server.

This is the database read behind every in-process BM25 rebuild (document
reindex/delete routes). Creates a throwaway database on the server named by
ODIRAG_BENCH_POSTGRES_URL (an admin URL of a disposable server; never
printed), fills it with synthetic documents and chunks, times the read and
the worst event-loop stall it causes, and drops the database.

    ODIRAG_BENCH_POSTGRES_URL=postgresql://USER@127.0.0.1:55432/postgres \\
      python scripts/perf/list_indexed_chunks_pg.py --documents 300 --chunks-per-document 40
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import psycopg
from psycopg import sql
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.base import Base
from app.models import Chunk, Document, Source
from app.repositories.indexing import IndexRepository

TICK_SECONDS = 0.005


async def fill(url: str, *, documents: int, chunks: int, content_chars: int) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
        source_id = (
            await connection.execute(
                insert(Source)
                .values(
                    source_key="bench",
                    name="bench",
                    domain="example.invalid",
                    homepage_url="https://example.invalid/",
                )
                .returning(Source.id)
            )
        ).scalar_one()
        body = "政策条款内容" * (content_chars // 6)
        for number in range(documents):
            document_pk = (
                await connection.execute(
                    insert(Document)
                    .values(
                        document_id=f"doc-{number:05d}",
                        title=f"通知{number}",
                        source_url=f"https://example.invalid/{number}",
                        source_id=source_id,
                        content=body,
                        raw_content=f"<html>{body}</html>",
                        final_status="approved",
                        index_status="indexed",
                        region="全国",
                    )
                    .returning(Document.id)
                )
            ).scalar_one()
            rows = []
            for index in range(chunks):
                text = f"第{index}段 " + body[index * 400 : index * 400 + 400]
                rows.append(
                    {
                        "chunk_id": f"doc-{number:05d}-{index:04d}",
                        "document_id": document_pk,
                        "chunk_index": index,
                        "content": text,
                        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                        "vector_status": "indexed",
                    }
                )
            await connection.execute(insert(Chunk), rows)
    await engine.dispose()


async def measure(url: str, repeats: int) -> dict[str, object]:
    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    durations: list[float] = []
    stalls: list[float] = []
    count = 0
    for _ in range(repeats):
        lateness: list[float] = []
        done = asyncio.Event()

        async def ticker(lateness: list[float] = lateness, done: asyncio.Event = done) -> None:
            while not done.is_set():
                expected = time.perf_counter() + TICK_SECONDS
                await asyncio.sleep(TICK_SECONDS)
                lateness.append(max(0.0, time.perf_counter() - expected))

        async with sessions() as session:
            tick = asyncio.create_task(ticker())
            await asyncio.sleep(0.02)
            started = time.perf_counter()
            records = await IndexRepository(session).list_indexed_chunks()
            durations.append(time.perf_counter() - started)
            done.set()
            await tick
        count = len(records)
        stalls.append(max(lateness))
    await engine.dispose()
    return {
        "records": count,
        "median_seconds": round(statistics.median(durations), 3),
        "median_max_loop_stall_ms": round(statistics.median(stalls) * 1000, 1),
        "repeats": repeats,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--documents", type=int, default=300)
    parser.add_argument("--chunks-per-document", type=int, default=40)
    parser.add_argument("--document-chars", type=int, default=16000)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    admin = os.environ.get("ODIRAG_BENCH_POSTGRES_URL")
    if not admin:
        raise SystemExit("set ODIRAG_BENCH_POSTGRES_URL to an admin URL of a disposable server")
    admin = admin.replace("postgresql+asyncpg:", "postgresql:")
    name = f"odirag_bench_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = admin.rsplit("/", 1)[0].replace("postgresql:", "postgresql+asyncpg:") + f"/{name}"
    try:
        asyncio.run(
            fill(
                url,
                documents=args.documents,
                chunks=args.chunks_per_document,
                content_chars=args.document_chars,
            )
        )
        result = asyncio.run(measure(url, args.repeats))
    finally:
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
    print(
        json.dumps(
            {
                "label": args.label,
                "documents": args.documents,
                "chunks_per_document": args.chunks_per_document,
                "document_chars": args.document_chars,
                **result,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
