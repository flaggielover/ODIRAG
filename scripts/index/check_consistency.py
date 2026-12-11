"""Offline corpus/index consistency check (database vs BM25 snapshot vs vectors).

Builds the manifest of what the database says is indexed, loads the BM25
snapshot the API would load, lists the vector collection's point summaries,
and prints a JSON report of added/modified/deleted documents and chunks and
of points from another embedding space. Exit code 0 = consistent,
1 = inconsistent, 2 = could not run a comparison.

Cost is proportional to the corpus (one DB query, one snapshot read, one
paged scroll of the collection without vectors). Run it after a rebuild, on a
schedule, or when the per-request ``index_inconsistent`` warning appears;
never per request.

It reads ODIRAG_* settings the same way the API does and never prints the
database or vector-store URL.
"""

from __future__ import annotations

# ruff: noqa: E402, I001

import argparse
import asyncio
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))

from app.config import Settings
from app.corpus import check_consistency, database_manifest
from app.database.session import DatabaseManager
from app.repositories.indexing import IndexRepository
from app.runtime import build_application_runtime


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, help="Also write the JSON report here")
    parser.add_argument(
        "--skip-vectors",
        action="store_true",
        help="Do not list the vector collection (database vs BM25 only)",
    )
    return parser.parse_args()


async def _run(arguments: argparse.Namespace) -> int:
    settings = Settings()
    runtime = build_application_runtime(settings)
    database = DatabaseManager(settings)
    try:
        async with database.session_factory() as session:
            records = await IndexRepository(session).list_indexed_chunks()
        expected = database_manifest(
            records,
            embedding=runtime.embedding_spec,
            chunking_signature=runtime.chunking_signature,
        )
        bm25 = runtime.bm25_index.manifest() if runtime.bm25_snapshot_path.is_file() else None
        vector_points = None
        lister = getattr(runtime.vector_store, "list_point_summaries", None)
        if not arguments.skip_vectors and lister is not None:
            vector_points = await lister()
        report = check_consistency(
            expected,
            bm25=bm25,
            vector_points=vector_points,
            expected_embedding=runtime.embedding_spec,
        )
    finally:
        await database.dispose()
        await runtime.close()
    payload = {
        "database_manifest_fingerprint": expected.fingerprint,
        "database_chunk_count": expected.chunk_count,
        "bm25_snapshot_path": str(runtime.bm25_snapshot_path),
        "bm25_manifest_fingerprint": bm25.fingerprint if bm25 is not None else None,
        "vector_point_count": len(vector_points) if vector_points is not None else None,
        **report.as_dict(),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    print(text)
    if arguments.output is not None:
        arguments.output.write_text(text + "\n", encoding="utf-8")
    if bm25 is None and vector_points is None:
        return 2
    return 0 if report.consistent else 1


def main() -> None:
    raise SystemExit(asyncio.run(_run(_arguments())))


if __name__ == "__main__":
    main()
