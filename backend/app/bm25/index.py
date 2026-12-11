from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

from app.corpus.manifest import ChunkEntry, CorpusManifest, EmbeddingSpec, content_sha256
from app.retrieval.models import RetrievalHit

SNAPSHOT_SCHEMA_VERSION = 2


@dataclass(frozen=True, slots=True)
class BM25Document:
    chunk_id: str
    document_id: str
    title: str
    content: str
    source_url: str
    metadata: dict[str, Any]


class BM25Index:
    def __init__(self) -> None:
        self._documents: list[BM25Document] = []
        self._tokenized_documents: list[list[str]] = []
        self._engine: BM25Okapi | None = None
        self._content_hashes: dict[str, str] = {}
        # Build identity recorded in (or loaded from) a schema-2 snapshot.
        self.embedding: EmbeddingSpec | None = None
        self.chunking_signature: str | None = None

    @property
    def document_count(self) -> int:
        return len(self._documents)

    def fingerprint(self) -> str:
        """Content hash of the indexed corpus (chunk ids and texts, order-independent)."""

        digest = hashlib.sha256()
        for chunk_id, content in sorted(
            (document.chunk_id, document.content) for document in self._documents
        ):
            digest.update(chunk_id.encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(content.encode("utf-8")).digest())
        return digest.hexdigest()

    def rebuild(self, documents: list[BM25Document]) -> None:
        self._documents = list(documents)
        self._tokenized_documents = [
            _tokenize(f"{document.title} {document.content}") for document in documents
        ]
        self._engine = BM25Okapi(self._tokenized_documents) if self._tokenized_documents else None
        # Computed once per build so per-request consistency checks are O(1).
        self._content_hashes = {
            document.chunk_id: content_sha256(document.content) for document in self._documents
        }

    def content_hash(self, chunk_id: str) -> str | None:
        return self._content_hashes.get(chunk_id)

    def manifest(self) -> CorpusManifest:
        return CorpusManifest.build(
            (
                ChunkEntry(
                    chunk_id=document.chunk_id,
                    document_id=document.document_id,
                    document_version=int(document.metadata.get("document_version") or 0),
                    content_sha256=self._content_hashes[document.chunk_id],
                )
                for document in self._documents
            ),
            embedding=self.embedding,
            chunking_signature=self.chunking_signature,
        )

    def save(self, path: Path) -> None:
        """Write the snapshot crash-consistently.

        A unique temporary file (concurrent rebuilds in one process used to
        share ``<name>.tmp``) is fsynced and atomically renamed over the
        snapshot; the previous snapshot is kept as ``<name>.prev`` for manual
        rollback. Readers see either the old or the new file, never a mix.
        """

        path.parent.mkdir(parents=True, exist_ok=True)
        manifest = self.manifest()
        payload = {
            "schema_version": SNAPSHOT_SCHEMA_VERSION,
            "generated_at": datetime.now(UTC).isoformat(),
            "manifest": {
                "fingerprint": manifest.fingerprint,
                "content_fingerprint": manifest.content_fingerprint(),
                "chunk_count": manifest.chunk_count,
                "embedding": manifest.to_json()["embedding"],
                "chunking_signature": manifest.chunking_signature,
            },
            "documents": [
                {
                    "chunk_id": document.chunk_id,
                    "document_id": document.document_id,
                    "title": document.title,
                    "content": document.content,
                    "source_url": document.source_url,
                    "metadata": document.metadata,
                }
                for document in self._documents
            ],
        }
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            if path.exists():
                _keep_previous(path)
            os.replace(temporary, path)
            _fsync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path) -> BM25Index:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("schema_version") not in (1, 2):
            raise ValueError("unsupported BM25 snapshot schema")
        raw_documents = payload.get("documents")
        if not isinstance(raw_documents, list):
            raise ValueError("BM25 snapshot documents must be a list")
        documents = []
        for item in raw_documents:
            if not isinstance(item, dict) or not isinstance(item.get("metadata"), dict):
                raise ValueError("invalid BM25 snapshot document")
            documents.append(
                BM25Document(
                    chunk_id=str(item["chunk_id"]),
                    document_id=str(item["document_id"]),
                    title=str(item["title"]),
                    content=str(item["content"]),
                    source_url=str(item["source_url"]),
                    metadata=dict(item["metadata"]),
                )
            )
        index = cls()
        index.rebuild(documents)
        header = payload.get("manifest")
        if payload.get("schema_version") == 2 and isinstance(header, dict):
            embedding = header.get("embedding")
            if isinstance(embedding, dict):
                index.embedding = EmbeddingSpec(
                    model=str(embedding["model"]),
                    version=str(embedding["version"]),
                    dimensions=int(embedding["dimensions"]),
                )
            signature = header.get("chunking_signature")
            index.chunking_signature = str(signature) if signature is not None else None
            if header.get("fingerprint") != index.manifest().fingerprint:
                raise ValueError("BM25 snapshot content does not match its manifest")
        return index

    def search(
        self, query: str, top_k: int, filters: dict[str, Any] | None = None
    ) -> list[RetrievalHit]:
        if self._engine is None or top_k <= 0:
            return []
        query_tokens = _tokenize(query)
        query_token_set = set(query_tokens)
        scores = self._engine.get_scores(query_tokens)
        candidates = []
        for index, score in enumerate(scores):
            document = self._documents[index]
            if query_token_set.intersection(self._tokenized_documents[index]) and _matches(
                document.metadata, filters or {}
            ):
                candidates.append((float(score), document))
        candidates.sort(key=lambda item: (-item[0], item[1].chunk_id))
        normalized_scores = _normalize([score for score, _document in candidates])
        return [
            RetrievalHit(
                document.chunk_id,
                document.document_id,
                document.content,
                document.title,
                document.source_url,
                normalized_scores[rank - 1],
                rank=rank,
                source="bm25",
                metadata=document.metadata,
            )
            for rank, (_score, document) in enumerate(candidates[:top_k], start=1)
        ]


def _tokenize(text: str) -> list[str]:
    return [token.lower() for token in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", text)]


def _matches(metadata: dict[str, Any], filters: dict[str, Any]) -> bool:
    for key, expected in filters.items():
        if key.endswith("_gte"):
            if metadata.get(key[:-4]) is None or str(metadata[key[:-4]]) < str(expected):
                return False
        elif key.endswith("_lte"):
            if metadata.get(key[:-4]) is None or str(metadata[key[:-4]]) > str(expected):
                return False
        elif metadata.get(key) != expected:
            return False
    return True


def _normalize(scores: list[float]) -> list[float]:
    if not scores:
        return []
    minimum = min(scores)
    maximum = max(scores)
    if maximum == minimum:
        return [1.0] * len(scores)
    return [(score - minimum) / (maximum - minimum) for score in scores]


def _keep_previous(path: Path) -> None:
    """Keep the current snapshot as ``<name>.prev`` without ever removing
    ``path`` (a hard link, else a copy, renamed into place), so a concurrent
    reader or a crash between steps never finds the snapshot missing."""

    staged = path.with_name(f".{path.name}.{uuid.uuid4().hex}.prev")
    try:
        try:
            os.link(path, staged)
        except OSError:
            shutil.copy2(path, staged)
        os.replace(staged, path.with_name(f"{path.name}.prev"))
    finally:
        staged.unlink(missing_ok=True)


def _fsync_directory(directory: Path) -> None:
    """Persist a rename (POSIX); a no-op where directories cannot be opened."""

    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)
