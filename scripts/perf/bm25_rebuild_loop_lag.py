"""Event-loop stall while the API rebuilds its in-process BM25 index.

Runs ``app.services.document_index.rebuild_runtime_bm25`` (the code path of
the reindex/delete document routes) over N synthetic chunk records from a
stub repository, while a ticker coroutine wakes every 5 ms and records how
late it was. The worst lateness is how long every other request on that
API process would have waited. Synthetic text; this machine's CPU.

    python scripts/perf/bm25_rebuild_loop_lag.py --sizes 10000 30000
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from bm25_search_latency import corpus

from app.repositories.indexing import IndexedChunkRecord
from app.services.document_index import rebuild_runtime_bm25

TICK_SECONDS = 0.005


class StubRepository:
    def __init__(self, records: list[IndexedChunkRecord]) -> None:
        self.records = records

    async def list_indexed_chunks(self) -> list[IndexedChunkRecord]:
        await asyncio.sleep(0)
        return self.records


def records(size: int) -> list[IndexedChunkRecord]:
    return [
        IndexedChunkRecord(
            chunk_id=document.chunk_id,
            document_id=document.document_id,
            title=document.title,
            content=document.content,
            source_url=document.source_url,
            source_id=1,
            source_name="bench",
            official_status="official",
            region=document.metadata["region"],
            city=None,
            document_type="policy",
            issuing_authority=None,
            document_number=None,
            publish_date=None,
            document_version=1,
            section_path=None,
            section_title=None,
            page_number=None,
        )
        for document in corpus(size, seed=20261211, chunk_chars=400)
    ]


async def measure(size: int) -> dict[str, float | int]:
    repository = StubRepository(records(size))
    with tempfile.TemporaryDirectory() as directory:
        runtime = SimpleNamespace(
            bm25_index=None,
            embedding_spec=None,
            chunking_signature=None,
            bm25_snapshot_path=Path(directory) / "bm25.json",
            bm25_rebuild_lock=asyncio.Lock(),  # ignored by code that predates the lock
        )
        lateness: list[float] = []
        done = asyncio.Event()

        async def ticker() -> None:
            while not done.is_set():
                expected = time.perf_counter() + TICK_SECONDS
                await asyncio.sleep(TICK_SECONDS)
                lateness.append(max(0.0, time.perf_counter() - expected))

        tick = asyncio.create_task(ticker())
        await asyncio.sleep(0.05)
        started = time.perf_counter()
        await rebuild_runtime_bm25(repository, runtime)  # type: ignore[arg-type]
        total = time.perf_counter() - started
        done.set()
        await tick
    ordered = sorted(lateness)
    return {
        "chunks": size,
        "rebuild_and_save_seconds": round(total, 3),
        "max_loop_stall_ms": round(ordered[-1] * 1000, 1),
        "p99_loop_stall_ms": round(ordered[int(0.99 * (len(ordered) - 1))] * 1000, 1),
        "ticks": len(ordered),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=[10000])
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    runs = [asyncio.run(measure(size)) for size in args.sizes]
    print(json.dumps({"label": args.label, "runs": runs}, indent=2))


if __name__ == "__main__":
    main()
