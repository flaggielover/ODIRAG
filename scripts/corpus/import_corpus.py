"""Import an exported corpus into the configured database and optionally index it.

Usage (repo root):
  python scripts/corpus/import_corpus.py --in corpus.jsonl [--index]
Refuses to run when ODIRAG_ENVIRONMENT=production. With --index, documents
are chunked, embedded and written to the configured vector store, and the
BM25 snapshot is rebuilt (same code path as the API).
"""

from __future__ import annotations

# ruff: noqa: E402, I001

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from app.config import Settings
from app.corpus.transfer import import_corpus, parse_records
from app.database.session import DatabaseManager
from app.repositories.indexing import IndexRepository
from app.runtime import build_application_runtime
from app.services.document_index import rebuild_runtime_bm25
from app.services.indexing import IndexingService


async def _run(arguments: argparse.Namespace) -> int:
    settings = Settings()
    if settings.environment == "production":
        print("refusing to import an experiment corpus into a production environment")
        return 2
    records = parse_records(arguments.input.read_text(encoding="utf-8").splitlines())
    database = DatabaseManager(settings)
    runtime = build_application_runtime(settings) if arguments.index else None
    try:
        async with database.session_factory() as session:
            inserted = await import_corpus(session, records)
            chunks = 0
            if runtime is not None:
                repository = IndexRepository(session)
                indexing = IndexingService(
                    repository,
                    runtime.chunker,
                    runtime.embedding_batcher,
                    runtime.vector_store,
                    dimensions=settings.embedding_dimensions,
                    embedding_version=settings.embedding_version,
                )
                for document_id in inserted:
                    chunks += (await indexing.index_document(document_id)).chunk_count
                await rebuild_runtime_bm25(repository, runtime)
    finally:
        await database.dispose()
        if runtime is not None:
            await runtime.close()
    print(
        json.dumps(
            {
                "records": len(records),
                "inserted": len(inserted),
                "indexed_chunks": chunks if arguments.index else None,
            }
        )
    )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--in", dest="input", type=Path, required=True)
    parser.add_argument("--index", action="store_true")
    raise SystemExit(asyncio.run(_run(parser.parse_args())))


if __name__ == "__main__":
    main()
