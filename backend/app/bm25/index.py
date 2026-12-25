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

import numpy as np
from numpy.typing import NDArray
from rank_bm25 import BM25Okapi

from app.corpus.manifest import ChunkEntry, CorpusManifest, EmbeddingSpec, content_sha256
from app.retrieval.models import RetrievalHit

SNAPSHOT_SCHEMA_VERSION = 2
_GENERIC_NAME = re.compile(
    r"(?:暂行|管理|实施|试行|工作|有关)*(?:办法|细则|通知|公告|文件|方案|规定|意见|决定|条例|政策)"
)
_EDITION = re.compile(r"[（(](?:试行|暂行|修订)[）)]$")


def _instrument_names(title: str) -> set[str]:
    """Conservative recall keys, never policy identity or answer evidence."""
    text = "".join(title.split()).casefold()
    forms = {text.strip("《》"), *re.findall(r"《([^《》]+)》", text)}
    forms.update({_EDITION.sub("", key) for key in forms})
    # A distinctive local name can be used without its administrative prefix.
    # Retain the complete name too. Do not match arbitrary short substrings.
    local = {re.sub(r"^[一-鿿]{1,6}?[省市县区]", "", key) for key in forms}
    forms.update(key for key in local if len(key) >= 6)
    return {key for key in forms if len(key) >= 3 and not _GENERIC_NAME.fullmatch(key)}


@dataclass(frozen=True, slots=True)
class BM25Document:
    chunk_id: str
    document_id: str
    title: str
    content: str
    source_url: str
    metadata: dict[str, Any]


class _PostingsScorer:
    """Okapi BM25 scored from an inverted index.

    ``rank_bm25.BM25Okapi.get_scores`` walks every document in Python for each
    query token, so a search cost O(corpus) however rare the query terms.
    This keeps the IDF table rank_bm25 computed (same epsilon floor) and
    evaluates its exact per-document expression, operation for operation, on
    the postings of each query token only. Documents outside every posting
    list would only have had ``+0.0`` added, so the scores are bit-identical;
    tests/unit/test_bm25_postings.py checks that against ``get_scores``.
    """

    __slots__ = ("avgdl", "b", "doc_len", "idf", "k1", "postings")

    def __init__(self, tokenized: list[list[str]]) -> None:
        engine = BM25Okapi(tokenized)
        self.k1 = float(engine.k1)
        self.b = float(engine.b)
        self.avgdl = float(engine.avgdl)
        self.idf: dict[str, float] = dict(engine.idf)
        self.doc_len: NDArray[np.int64] = np.array(engine.doc_len, dtype=np.int64)
        grouped: dict[str, tuple[list[int], list[int]]] = {}
        for index, frequencies in enumerate(engine.doc_freqs):
            for token, frequency in frequencies.items():
                indices, counts = grouped.setdefault(token, ([], []))
                indices.append(index)
                counts.append(frequency)
        self.postings: dict[str, tuple[NDArray[np.intp], NDArray[np.int64]]] = {
            token: (np.array(indices, dtype=np.intp), np.array(counts, dtype=np.int64))
            for token, (indices, counts) in grouped.items()
        }

    def score(self, query_tokens: list[str]) -> tuple[NDArray[np.intp], NDArray[np.float64]]:
        """Return (sorted indices of documents sharing a query token, their scores)."""

        matched = [
            self.postings[token] for token in dict.fromkeys(query_tokens) if token in self.postings
        ]
        if not matched:
            return np.empty(0, dtype=np.intp), np.empty(0, dtype=np.float64)
        candidates = np.unique(np.concatenate([indices for indices, _counts in matched]))
        scores = np.zeros(len(candidates))
        # Same token order (duplicates included) and the same expression as
        # BM25Okapi.get_scores, restricted to each token's postings.
        for token in query_tokens:
            posting = self.postings.get(token)
            if posting is None:
                continue
            indices, q_freq = posting
            doc_len = self.doc_len[indices]
            positions = np.searchsorted(candidates, indices)
            scores[positions] += (self.idf.get(token) or 0) * (
                q_freq
                * (self.k1 + 1)
                / (q_freq + self.k1 * (1 - self.b + self.b * doc_len / self.avgdl))
            )
        return candidates, scores


class BM25Index:
    def __init__(self) -> None:
        self._documents: list[BM25Document] = []
        self._titles: dict[str, set[str]] = {}
        self._scorer: _PostingsScorer | None = None
        self._chunk_order: NDArray[np.intp] = np.empty(0, dtype=np.intp)
        self._content_hashes: dict[str, str] = {}
        self._retrieval_fingerprint: str | None = None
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

    def retrieval_fingerprint(self) -> str:
        """Hash of every field that can change ranking, filtering or citations.

        ``fingerprint()`` covers chunk ids and texts only (it identifies the
        content and stays unchanged for snapshot compatibility). Search also
        tokenises the title and filters on metadata, and citations carry the
        document id and source URL, so evaluation compares this value
        instead. Order-independent; computed once per build (an index is not
        mutated after it is built and swapped in).
        """

        if self._retrieval_fingerprint is None:
            digest = hashlib.sha256()
            for document in sorted(self._documents, key=lambda item: item.chunk_id):
                fields = json.dumps(
                    [
                        document.chunk_id,
                        document.document_id,
                        document.title,
                        self._content_hashes[document.chunk_id],
                        document.source_url,
                        document.metadata,
                    ],
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                )
                digest.update(hashlib.sha256(fields.encode("utf-8")).digest())
            self._retrieval_fingerprint = digest.hexdigest()
        return self._retrieval_fingerprint

    def rebuild(self, documents: list[BM25Document]) -> None:
        documents = list(documents)
        tokenized = [_tokenize(f"{document.title} {document.content}") for document in documents]
        # The token lists are not kept: the postings hold everything search
        # needs (they used to be retained only for a per-search overlap test).
        scorer = _PostingsScorer(tokenized) if tokenized else None
        ranks = np.empty(len(documents), dtype=np.intp)
        ranks[sorted(range(len(documents)), key=lambda index: documents[index].chunk_id)] = (
            np.arange(len(documents), dtype=np.intp)
        )
        titles: dict[str, set[str]] = {}
        for document in documents:
            for title in _instrument_names(document.title or ""):
                titles.setdefault(title[0], set()).add(title)
        self._titles = titles
        self._documents = documents
        self._chunk_order = ranks
        self._scorer = scorer
        # Computed once per build so per-request consistency checks are O(1).
        self._content_hashes = {
            document.chunk_id: content_sha256(document.content) for document in self._documents
        }
        self._retrieval_fingerprint = None

    def mentions_title(self, query: str) -> bool:
        """Look up full titles and their bounded recall variants in the current snapshot."""
        text = "".join(query.split()).casefold()
        return any(title in text for char in set(text) for title in self._titles.get(char, ()))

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
        scorer = self._scorer
        if scorer is None or top_k <= 0:
            return []
        # Candidates are the documents sharing at least one query token (as
        # before), in the original order: score descending, then chunk_id.
        candidates, scores = scorer.score(_tokenize(query))
        if filters:
            keep = np.fromiter(
                (_matches(self._documents[index].metadata, filters) for index in candidates),
                dtype=bool,
                count=len(candidates),
            )
            candidates, scores = candidates[keep], scores[keep]
        if not len(candidates):
            return []
        order = np.lexsort((self._chunk_order[candidates], -scores))[:top_k]
        minimum = float(scores.min())
        maximum = float(scores.max())
        hits = []
        for rank, position in enumerate(order, start=1):
            document = self._documents[int(candidates[position])]
            score = float(scores[position])
            normalized = 1.0 if maximum == minimum else (score - minimum) / (maximum - minimum)
            hits.append(
                RetrievalHit(
                    document.chunk_id,
                    document.document_id,
                    document.content,
                    document.title,
                    document.source_url,
                    normalized,
                    rank=rank,
                    source="bm25",
                    metadata=document.metadata,
                )
            )
        return hits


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
