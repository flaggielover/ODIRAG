"""Corpus manifest: what an index was built from, content-addressed.

A manifest lists every indexed chunk with its document, document version and
the SHA-256 of its text, plus the embedding space and chunking configuration
the index was built with. Its ``fingerprint`` changes whenever any of those
change, so two indexes (BM25 snapshot, vector collection) built from the same
manifest can be linked by one id, and two manifests can be diffed into added,
modified and deleted documents and chunks.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

MANIFEST_SCHEMA_VERSION = 1


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class EmbeddingSpec:
    model: str
    version: str
    dimensions: int


@dataclass(frozen=True, slots=True)
class ChunkEntry:
    chunk_id: str
    document_id: str
    document_version: int
    content_sha256: str


@dataclass(frozen=True, slots=True)
class CorpusManifest:
    entries: tuple[ChunkEntry, ...]
    embedding: EmbeddingSpec | None = None
    chunking_signature: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        entries: Iterable[ChunkEntry],
        *,
        embedding: EmbeddingSpec | None = None,
        chunking_signature: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> CorpusManifest:
        ordered = tuple(sorted(entries, key=lambda entry: entry.chunk_id))
        duplicates = {
            ordered[i].chunk_id
            for i in range(1, len(ordered))
            if ordered[i].chunk_id == ordered[i - 1].chunk_id
        }
        if duplicates:
            raise ValueError(f"duplicate chunk ids in manifest: {sorted(duplicates)[:5]}")
        return cls(ordered, embedding, chunking_signature, dict(metadata or {}))

    @property
    def chunk_count(self) -> int:
        return len(self.entries)

    def by_chunk(self) -> dict[str, ChunkEntry]:
        return {entry.chunk_id: entry for entry in self.entries}

    def document_fingerprints(self) -> dict[str, str]:
        """Per document: hash of its (chunk id, content hash) pairs and version."""

        grouped: dict[str, list[ChunkEntry]] = {}
        for entry in self.entries:
            grouped.setdefault(entry.document_id, []).append(entry)
        result: dict[str, str] = {}
        for document_id, entries in grouped.items():
            digest = hashlib.sha256()
            for entry in sorted(entries, key=lambda item: item.chunk_id):
                digest.update(
                    f"{entry.chunk_id}\0{entry.document_version}\0{entry.content_sha256}\n".encode()
                )
            result[document_id] = digest.hexdigest()
        return result

    def content_fingerprint(self) -> str:
        """Hash of the chunk entries only (independent of embedding space)."""

        digest = hashlib.sha256()
        for entry in self.entries:
            digest.update(
                f"{entry.chunk_id}\0{entry.document_id}\0{entry.document_version}\0"
                f"{entry.content_sha256}\n".encode()
            )
        return digest.hexdigest()

    @property
    def fingerprint(self) -> str:
        """Identity of the index build: content + embedding space + chunking."""

        payload = {
            "schema": MANIFEST_SCHEMA_VERSION,
            "content": self.content_fingerprint(),
            "embedding": asdict(self.embedding) if self.embedding is not None else None,
            "chunking": self.chunking_signature,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "fingerprint": self.fingerprint,
            "content_fingerprint": self.content_fingerprint(),
            "chunk_count": self.chunk_count,
            "embedding": asdict(self.embedding) if self.embedding is not None else None,
            "chunking_signature": self.chunking_signature,
            "metadata": dict(self.metadata),
            "entries": [asdict(entry) for entry in self.entries],
        }

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> CorpusManifest:
        if payload.get("schema_version") != MANIFEST_SCHEMA_VERSION:
            raise ValueError("unsupported corpus manifest schema")
        embedding = payload.get("embedding")
        manifest = cls.build(
            (
                ChunkEntry(
                    chunk_id=str(item["chunk_id"]),
                    document_id=str(item["document_id"]),
                    document_version=int(item["document_version"]),
                    content_sha256=str(item["content_sha256"]),
                )
                for item in payload.get("entries") or []
            ),
            embedding=(
                EmbeddingSpec(
                    model=str(embedding["model"]),
                    version=str(embedding["version"]),
                    dimensions=int(embedding["dimensions"]),
                )
                if isinstance(embedding, Mapping)
                else None
            ),
            chunking_signature=payload.get("chunking_signature"),
            metadata=payload.get("metadata") or {},
        )
        recorded = payload.get("fingerprint")
        if recorded is not None and recorded != manifest.fingerprint:
            raise ValueError("corpus manifest fingerprint does not match its entries")
        return manifest


@dataclass(frozen=True, slots=True)
class ManifestDiff:
    added_chunks: tuple[str, ...]
    deleted_chunks: tuple[str, ...]
    modified_chunks: tuple[str, ...]
    added_documents: tuple[str, ...]
    deleted_documents: tuple[str, ...]
    modified_documents: tuple[str, ...]
    embedding_changed: bool
    chunking_changed: bool

    @property
    def empty(self) -> bool:
        return not (
            self.added_chunks
            or self.deleted_chunks
            or self.modified_chunks
            or self.embedding_changed
            or self.chunking_changed
        )

    def as_dict(self, *, limit: int = 50) -> dict[str, Any]:
        def head(values: tuple[str, ...]) -> dict[str, Any]:
            return {"count": len(values), "ids": list(values[:limit])}

        return {
            "empty": self.empty,
            "added_chunks": head(self.added_chunks),
            "deleted_chunks": head(self.deleted_chunks),
            "modified_chunks": head(self.modified_chunks),
            "added_documents": head(self.added_documents),
            "deleted_documents": head(self.deleted_documents),
            "modified_documents": head(self.modified_documents),
            "embedding_changed": self.embedding_changed,
            "chunking_changed": self.chunking_changed,
        }


def diff_manifests(expected: CorpusManifest, actual: CorpusManifest) -> ManifestDiff:
    """What ``actual`` (an index) lacks, has extra, or holds stale relative to ``expected``.

    ``added`` = in expected only (not yet indexed); ``deleted`` = in actual only
    (should have been removed); ``modified`` = same id, different content,
    document or version.
    """

    left = expected.by_chunk()
    right = actual.by_chunk()
    added = tuple(sorted(set(left) - set(right)))
    deleted = tuple(sorted(set(right) - set(left)))
    modified = tuple(sorted(cid for cid in set(left) & set(right) if left[cid] != right[cid]))
    left_docs = expected.document_fingerprints()
    right_docs = actual.document_fingerprints()
    return ManifestDiff(
        added_chunks=added,
        deleted_chunks=deleted,
        modified_chunks=modified,
        added_documents=tuple(sorted(set(left_docs) - set(right_docs))),
        deleted_documents=tuple(sorted(set(right_docs) - set(left_docs))),
        modified_documents=tuple(
            sorted(d for d in set(left_docs) & set(right_docs) if left_docs[d] != right_docs[d])
        ),
        embedding_changed=(
            expected.embedding is not None
            and actual.embedding is not None
            and expected.embedding != actual.embedding
        ),
        chunking_changed=(
            expected.chunking_signature is not None
            and actual.chunking_signature is not None
            and expected.chunking_signature != actual.chunking_signature
        ),
    )
