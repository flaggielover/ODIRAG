"""Offline, in-process BM25 alignment probe. Never installs or writes an index."""

from __future__ import annotations

import asyncio
import json
import math
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.bm25 import BM25Index
from app.corpus import check_consistency
from app.database.session import DatabaseManager
from app.repositories.indexing import IndexRepository
from app.runtime import ApplicationRuntime
from app.services.bm25 import BM25RebuildService


@dataclass(frozen=True)
class Alignment:
    state: str
    live_matches: bool = False
    disk_matches: bool = False
    vector_status: str = "unknown"


def _token(path: Path, limit: int) -> tuple[int, ...]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        raise ValueError("snapshot size or type")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _read(path: Path, limit: int) -> dict[str, Any]:
    with path.open("rb") as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("oversized snapshot")
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(value, dict) or set(value) != {
        "schema_version",
        "documents",
        "manifest",
        "generated_at",
    }:
        raise ValueError("unexpected snapshot")
    if type(value["schema_version"]) is not int or value["schema_version"] != 2:
        raise ValueError("unsupported schema")
    return value


def _canonical(value: Any) -> str:
    return json.dumps(value, allow_nan=False, ensure_ascii=False, sort_keys=True)


def _documents(index: BM25Index) -> str:
    # Only the full set of indexed fields can detect metadata drift. The cached
    # retrieval fingerprint alone cannot detect an in-place metadata edit.
    return _canonical([asdict(record) for record in index._documents])


def _compare(live: BM25Index, rebuilt: BM25Index, snapshot: dict[str, Any]) -> tuple[bool, bool]:
    manifest = rebuilt.manifest()
    header = {
        "fingerprint": manifest.fingerprint,
        "content_fingerprint": manifest.content_fingerprint(),
        "chunk_count": manifest.chunk_count,
        "embedding": manifest.to_json()["embedding"],
        "chunking_signature": manifest.chunking_signature,
    }
    docs = _documents(rebuilt)
    disk_ok = (
        _canonical(snapshot["manifest"]) == _canonical(header)
        and _canonical(snapshot["documents"]) == docs
    )
    live_ok = (
        live.manifest().fingerprint == manifest.fingerprint
        and live.retrieval_fingerprint() == rebuilt.retrieval_fingerprint()
        and _documents(live) == docs
    )
    return live_ok, disk_ok


async def _rebuild(runtime: ApplicationRuntime, db: DatabaseManager) -> BM25Index:
    async with db.session_factory() as session:
        service = BM25RebuildService(
            IndexRepository(session),
            embedding=runtime.embedding_spec,
            chunking_signature=runtime.chunking_signature,
        )
        return await service.build_index()


def _state(live: bool, disk: bool, vector_status: str, count: int) -> str:
    if not count:
        return "empty_corpus"
    if not disk:
        return "disk_drift"
    if not live:
        return "live_drift"
    return "aligned" if vector_status == "consistent" else "vector_unverified"


def _same_build(left: BM25Index, right: BM25Index) -> bool:
    return (
        left.retrieval_fingerprint() == right.retrieval_fingerprint()
        and left.manifest().fingerprint == right.manifest().fingerprint
    )


async def _sample(runtime: ApplicationRuntime, db: DatabaseManager, limit: int) -> Alignment:
    path = runtime.bm25_snapshot_path
    live = runtime.bm25_index
    before = await asyncio.to_thread(_token, path, limit)
    snapshot = await asyncio.to_thread(_read, path, limit)
    trusted = await _rebuild(runtime, db)
    lister = getattr(runtime.vector_store, "list_point_summaries", None)
    points = await lister() if lister else None
    expected = await asyncio.to_thread(trusted.manifest)
    vector_report = await asyncio.to_thread(
        check_consistency,
        expected,
        bm25=expected,
        vector_points=points,
        expected_embedding=runtime.embedding_spec,
    )
    live_ok, disk_ok = await asyncio.to_thread(_compare, live, trusted, snapshot)
    after = await _rebuild(runtime, db)
    if not await asyncio.to_thread(_same_build, trusted, after):
        return Alignment("changed_during_check")
    if before != await asyncio.to_thread(_token, path, limit) or live is not runtime.bm25_index:
        return Alignment("changed_during_check")
    status = vector_report.status
    return Alignment(
        _state(live_ok, disk_ok, status, trusted.document_count), live_ok, disk_ok, status
    )


async def inspect_loaded(
    runtime: ApplicationRuntime,
    db: DatabaseManager,
    *,
    max_bytes: int = 64 * 1024 * 1024,
    budget_s: float = 30.0,
) -> Alignment:
    """Pass the existing worker runtime, not a newly constructed surrogate.

    Two independent database reads bracket the vector scan. This is a
    diagnostic observation under quiescence, not a cross-store transaction.
    """
    if (
        type(max_bytes) is not int
        or not 0 < max_bytes < 2**63 - 1
        or type(budget_s) not in (int, float)
        or not math.isfinite(budget_s)
        or budget_s <= 0
    ):
        raise ValueError("invalid offline budget")
    try:
        async with asyncio.timeout(budget_s):
            async with runtime.bm25_rebuild_lock:
                return await _sample(runtime, db, max_bytes)
    except TimeoutError:
        return Alignment("timeout")
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        return Alignment("snapshot_unavailable")
