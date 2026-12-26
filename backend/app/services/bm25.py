from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio

from app.bm25 import BM25Document, BM25Index
from app.corpus import EmbeddingSpec
from app.repositories.indexing import CompleteBodyMetadata, IndexedChunkRecord, IndexRepository


@dataclass(frozen=True, slots=True)
class BM25RebuildResult:
    document_count: int
    snapshot_path: Path


class BM25RebuildService:
    def __init__(
        self,
        repository: IndexRepository,
        *,
        embedding: EmbeddingSpec | None = None,
        chunking_signature: str | None = None,
    ) -> None:
        self.repository = repository
        # Recorded in the snapshot manifest so the snapshot names the embedding
        # space and chunking it belongs with (None: unknown, as in schema 1).
        self.embedding = embedding
        self.chunking_signature = chunking_signature

    async def rebuild(self, snapshot_path: Path) -> BM25RebuildResult:
        index = await self.build_index()
        await anyio.to_thread.run_sync(index.save, snapshot_path)
        return BM25RebuildResult(index.document_count, snapshot_path)

    async def build_index(self) -> BM25Index:
        records = await self.repository.list_indexed_chunks()
        # Tokenising and indexing is seconds of CPU for a large corpus; on the
        # event loop it stalled every other request of the API process. The
        # index is new and unshared until returned, so a thread is safe.
        return await anyio.to_thread.run_sync(self._build, records)

    def _build(self, records: list[IndexedChunkRecord]) -> BM25Index:
        index = BM25Index()
        index.embedding = self.embedding
        index.chunking_signature = self.chunking_signature
        index.rebuild([self._document(record) for record in records])
        return index

    @staticmethod
    def _document(record: IndexedChunkRecord) -> BM25Document:
        metadata: dict[str, Any] = {
            "source_id": record.source_id,
            "source_name": record.source_name,
            "official_status": record.official_status,
            "region": record.region,
            "city": record.city,
            "document_type": record.document_type,
            "issuing_authority": record.issuing_authority,
            "document_number": record.document_number,
            "publish_date": (record.publish_date.isoformat() if record.publish_date else None),
            "document_version": record.document_version,
            "chunk_index": record.chunk_index,
            "attachment_id": record.attachment_id,
            "section_path": record.section_path,
            "section_title": record.section_title,
            "page_number": record.page_number,
        }
        values = {key: value for key, value in metadata.items() if value is not None}
        # Do not add filterable or searchable keys, or persist an untrusted
        # assertion of completeness in a snapshot or trace.
        if record.complete_body and "《" in record.content:
            verified = CompleteBodyMetadata(values)
            verified.record = record
            values = verified
        return BM25Document(
            chunk_id=record.chunk_id,
            document_id=record.document_id,
            title=record.title,
            content=record.content,
            source_url=record.source_url,
            metadata=values,
        )
