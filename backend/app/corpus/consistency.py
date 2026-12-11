"""Index consistency: full offline check and a cheap per-request monitor.

Three copies of the corpus must agree: the database (source of truth for
what is approved and indexed), the BM25 snapshot loaded by each API process,
and the vector collection shared by all processes. They drift when a rebuild
fails half-way, when one API process reindexes and the others keep an old
in-process BM25 index (audit R-06), or when the embedding model changes
without re-embedding every point.

* :func:`check_consistency` compares full manifests (offline / scheduled;
  cost proportional to the corpus).
* :class:`IndexConsistencyMonitor` checks only the vector hits of one request
  against the in-process BM25 index (O(k) dictionary lookups), so retrieval
  can flag divergence without a full scan per request.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.corpus.manifest import (
    ChunkEntry,
    CorpusManifest,
    EmbeddingSpec,
    ManifestDiff,
    content_sha256,
    diff_manifests,
)


@dataclass(frozen=True, slots=True)
class VectorPointSummary:
    point_id: str
    document_id: str
    document_version: int | None
    content_sha256: str | None
    embedding_model: str | None = None
    embedding_version: str | None = None


@dataclass(frozen=True, slots=True)
class ConsistencyReport:
    database_vs_bm25: ManifestDiff | None
    database_vs_vector: ManifestDiff | None
    bm25_vs_vector: ManifestDiff | None
    vector_points_without_content_hash: int = 0
    vector_points_without_embedding_version: int = 0
    vector_points_with_other_embedding: int = 0
    notes: tuple[str, ...] = field(default_factory=tuple)
    # Whether vector points could be checked against an expected embedding space.
    embedding_space_checked: bool = False
    vector_points_without_embedding_model: int = 0

    @property
    def status(self) -> str:
        """``consistent``, ``inconsistent``, ``partial`` or ``unknown``.

        * inconsistent: a comparison that ran found a difference (whatever
          was not compared);
        * unknown: no comparison ran;
        * partial: what was compared agrees, but a comparison or the
          embedding-space check did not run, or a point lacks its embedding
          model or version (see ``notes``);
        * consistent: database, BM25 and vectors were all compared, agree,
          and every vector point records the expected embedding model and
          version.
        """

        diffs = (self.database_vs_bm25, self.database_vs_vector, self.bm25_vs_vector)
        if any(diff is not None and not diff.empty for diff in diffs) or (
            self.vector_points_with_other_embedding
        ):
            return "inconsistent"
        if all(diff is None for diff in diffs):
            return "unknown"
        complete = (
            all(diff is not None for diff in diffs)
            and self.embedding_space_checked
            and self.vector_points_without_embedding_version == 0
            and self.vector_points_without_embedding_model == 0
        )
        return "consistent" if complete else "partial"

    @property
    def consistent(self) -> bool:
        """True only for a complete three-way check that found no difference."""

        return self.status == "consistent"

    def as_dict(self) -> dict[str, Any]:
        def render(diff: ManifestDiff | None) -> dict[str, Any] | None:
            return diff.as_dict() if diff is not None else None

        return {
            "status": self.status,
            "consistent": self.consistent,
            "database_vs_bm25": render(self.database_vs_bm25),
            "database_vs_vector": render(self.database_vs_vector),
            "bm25_vs_vector": render(self.bm25_vs_vector),
            "vector_points_without_content_hash": self.vector_points_without_content_hash,
            "vector_points_without_embedding_version": (
                self.vector_points_without_embedding_version
            ),
            "vector_points_without_embedding_model": self.vector_points_without_embedding_model,
            "vector_points_with_other_embedding": self.vector_points_with_other_embedding,
            "notes": list(self.notes),
        }


class _ChunkRecord(Protocol):
    @property
    def chunk_id(self) -> str: ...

    @property
    def document_id(self) -> str: ...

    @property
    def document_version(self) -> int: ...

    @property
    def content(self) -> str: ...


def database_manifest(
    records: Iterable[_ChunkRecord],
    *,
    embedding: EmbeddingSpec | None = None,
    chunking_signature: str | None = None,
) -> CorpusManifest:
    """Manifest of what the database says is indexed (the source of truth)."""

    return CorpusManifest.build(
        (
            ChunkEntry(
                chunk_id=record.chunk_id,
                document_id=record.document_id,
                document_version=record.document_version,
                content_sha256=content_sha256(record.content),
            )
            for record in records
        ),
        embedding=embedding,
        chunking_signature=chunking_signature,
    )


def vector_manifest(points: Iterable[VectorPointSummary]) -> tuple[CorpusManifest, int]:
    """Manifest of a vector collection; points without a content hash are
    entered with an empty hash (they always differ) and counted."""

    unhashed = 0
    entries = []
    for point in points:
        if point.content_sha256 is None:
            unhashed += 1
        entries.append(
            ChunkEntry(
                chunk_id=point.point_id,
                document_id=point.document_id,
                document_version=point.document_version or 0,
                content_sha256=point.content_sha256 or "",
            )
        )
    return CorpusManifest.build(entries), unhashed


def check_consistency(
    database: CorpusManifest,
    *,
    bm25: CorpusManifest | None,
    vector_points: Sequence[VectorPointSummary] | None,
    expected_embedding: EmbeddingSpec | None = None,
) -> ConsistencyReport:
    notes: list[str] = []
    database_vs_bm25 = diff_manifests(database, bm25) if bm25 is not None else None
    if bm25 is None:
        notes.append("BM25 manifest not available: not compared")
    database_vs_vector = bm25_vs_vector = None
    unhashed = without_version = without_model = other_embedding = 0
    if vector_points is None:
        notes.append("vector point list not available (not supported or skipped): not compared")
    else:
        vectors, unhashed = vector_manifest(vector_points)
        database_vs_vector = diff_manifests(database, vectors)
        bm25_vs_vector = diff_manifests(bm25, vectors) if bm25 is not None else None
        for point in vector_points:
            # Model and version are separate facts: a known conflict in either
            # is a different embedding space even if the other is missing
            # (P2-04-R); a missing one only leaves the check incomplete.
            without_model += point.embedding_model is None
            without_version += point.embedding_version is None
            if expected_embedding is not None and (
                (
                    point.embedding_model is not None
                    and point.embedding_model != expected_embedding.model
                )
                or (
                    point.embedding_version is not None
                    and point.embedding_version != expected_embedding.version
                )
            ):
                other_embedding += 1
        if without_version or without_model:
            notes.append(
                "points without an embedding model or version (e.g. indexed before "
                "Phase 1.5) cannot be placed in an embedding space; re-index them to "
                "make embedding-space checks complete"
            )
        if expected_embedding is None:
            notes.append("no expected embedding space configured: vector embeddings not checked")
    return ConsistencyReport(
        database_vs_bm25=database_vs_bm25,
        database_vs_vector=database_vs_vector,
        bm25_vs_vector=bm25_vs_vector,
        vector_points_without_content_hash=unhashed,
        vector_points_without_embedding_version=without_version,
        vector_points_with_other_embedding=other_embedding,
        notes=tuple(notes),
        embedding_space_checked=vector_points is not None and expected_embedding is not None,
        vector_points_without_embedding_model=without_model,
    )


# Exit codes of scripts/index/check_consistency.py.
EXIT_CODES = {"consistent": 0, "inconsistent": 1, "unknown": 2, "partial": 3}


def exit_code_for(report: ConsistencyReport, *, allow_partial: bool = False) -> int:
    """0 consistent, 1 inconsistent, 2 nothing compared, 3 partial (0 if allowed)."""

    if report.status == "partial" and allow_partial:
        return 0
    return EXIT_CODES[report.status]


class _HashLookup(Protocol):
    def content_hash(self, chunk_id: str) -> str | None: ...


class _Hit(Protocol):
    @property
    def chunk_id(self) -> str: ...

    @property
    def metadata(self) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class HitObservation:
    checked: int
    missing_in_bm25: int
    content_mismatch: int
    embedding_mismatch: int

    @property
    def inconsistent(self) -> bool:
        return bool(self.missing_in_bm25 or self.content_mismatch or self.embedding_mismatch)

    def warning(self) -> str:
        return (
            "index_inconsistent:"
            f"missing_in_bm25={self.missing_in_bm25},"
            f"content_mismatch={self.content_mismatch},"
            f"embedding_mismatch={self.embedding_mismatch}"
        )


class IndexConsistencyMonitor:
    """Per-request check of vector hits against the in-process BM25 index.

    Cost: one dictionary lookup and string comparison per vector hit; BM25
    content hashes are computed once when the index is built.
    ``missing_in_bm25`` with a BM25 filter applied is expected (the hit may be
    filtered out of BM25 results but still be indexed): the check uses the
    whole BM25 corpus, not the filtered result list.
    """

    def __init__(
        self,
        *,
        expected_embedding_model: str | None = None,
        expected_embedding_version: str | None = None,
    ) -> None:
        self.expected_embedding_model = expected_embedding_model
        self.expected_embedding_version = expected_embedding_version

    def observe(self, hits: Sequence[_Hit], bm25: _HashLookup) -> HitObservation:
        missing = mismatch = embedding = 0
        for hit in hits:
            known = bm25.content_hash(hit.chunk_id)
            payload_hash = hit.metadata.get("content_hash")
            if known is None:
                missing += 1
            elif isinstance(payload_hash, str) and payload_hash and payload_hash != known:
                mismatch += 1
            version = hit.metadata.get("embedding_version")
            model = hit.metadata.get("embedding_model")
            if (
                self.expected_embedding_version is not None
                and version is not None
                and version != self.expected_embedding_version
            ) or (
                self.expected_embedding_model is not None
                and model is not None
                and model != self.expected_embedding_model
            ):
                embedding += 1
        return HitObservation(len(hits), missing, mismatch, embedding)
