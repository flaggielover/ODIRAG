"""Offline only. Verify a frozen snapshot against one trusted DB build; publish neither."""

from __future__ import annotations

import asyncio
import json
import math
import tempfile
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from app.bm25 import BM25Index
from app.services.bm25 import BM25RebuildService


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(items)) != len(items):
        raise ValueError("duplicate JSON key")
    return dict(items)


def _read(path: Path, max_bytes: int, max_documents: int) -> tuple[bytes, dict[str, Any]]:
    with path.open("rb") as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("snapshot byte budget exceeded")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict) or set(data) != {
        "schema_version",
        "generated_at",
        "manifest",
        "documents",
    }:
        raise ValueError("unexpected snapshot structure")
    if type(data["schema_version"]) is not int or data["schema_version"] != 2:
        raise ValueError("a schema-2 manifest is required")
    created = data["generated_at"]
    if not isinstance(created, str) or datetime.fromisoformat(created).tzinfo is None:
        raise ValueError("missing snapshot timestamp or timezone")
    docs = data["documents"]
    if not isinstance(docs, list) or len(docs) > max_documents:
        raise ValueError("invalid document list or document budget exceeded")
    return raw, data


def _canonical(value: Any) -> str:
    # Exact JSON types matter: True, 1 and 1.0 compare equal in Python.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def _compare(data: dict[str, Any], index: BM25Index) -> None:
    docs = data["documents"]
    if len(docs) != index.document_count:
        raise ValueError("different document count")
    # BM25Index has no public enumerator. Read only its stored records, never
    # infer the corpus from top-k results. Bind ordering as well as identity.
    for candidate, record in zip(docs, index._documents, strict=True):
        if _canonical(candidate) != _canonical(asdict(record)):
            raise ValueError("document or metadata mismatch")
    manifest = index.manifest()
    expected = {
        "fingerprint": manifest.fingerprint,
        "content_fingerprint": manifest.content_fingerprint(),
        "chunk_count": manifest.chunk_count,
        "embedding": asdict(index.embedding) if index.embedding is not None else None,
        "chunking_signature": index.chunking_signature,
    }
    if _canonical(data["manifest"]) != _canonical(expected):
        raise ValueError("manifest mismatch")


def _verify(raw: bytes, data: dict[str, Any], trusted: BM25Index) -> None:
    # Reject drift before doing a second tokenisation. Give load() exactly
    # the checked bytes, even if another writer replaces the original path.
    _compare(data, trusted)
    with tempfile.TemporaryDirectory() as directory:
        frozen = Path(directory) / "snapshot.json"
        frozen.write_bytes(raw)
        loaded = BM25Index.load(frozen)
    _compare(data, loaded)
    if loaded.fingerprint() != trusted.fingerprint():
        raise ValueError("content fingerprint mismatch")
    if loaded.retrieval_fingerprint() != trusted.retrieval_fingerprint():
        raise ValueError("retrieval fingerprint mismatch")


async def verified_reload(
    path: Path,
    service: BM25RebuildService,
    *,
    max_bytes: int,
    max_documents: int,
    timeout_seconds: float,
) -> BM25Index:
    """Return only a fresh DB-backed index. No startup hook, swap or overwrite.

    The caller supplies offline budgets. Expiry prevents acceptance of a late
    result; a running synchronous worker may still complete in the background.
    """
    if any(type(x) is not int or x <= 0 for x in (max_bytes, max_documents)):
        raise ValueError("positive integer snapshot budgets required")
    if (
        isinstance(timeout_seconds, bool)
        or not math.isfinite(timeout_seconds)
        or timeout_seconds <= 0
    ):
        raise ValueError("finite positive timeout required")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_seconds
    async with asyncio.timeout_at(deadline):
        raw, data = await asyncio.to_thread(_read, path, max_bytes, max_documents)
        trusted = await service.build_index()
        if loop.time() >= deadline:
            raise TimeoutError("database rebuild exceeded budget")
        await asyncio.to_thread(_verify, raw, data, trusted)
        if loop.time() >= deadline:
            raise TimeoutError("snapshot verification exceeded budget")
    return trusted
