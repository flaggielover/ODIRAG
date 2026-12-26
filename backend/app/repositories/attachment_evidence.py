"""Check attachment hits against the current database before fusion or reranking."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.models import Attachment, Chunk, Document, Source
from app.repositories.attachment_snapshot import current_snapshots
from app.retrieval.models import RetrievalHit


class AttachmentEvidence:
    """One request-scoped read for both channels, independent of cached ORM instances."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @asynccontextmanager
    async def _reader(self) -> AsyncIterator[AsyncSession]:
        # Share any active transaction (including uncommitted revocations).
        # Otherwise do not start one on an idle evaluation or shadow session.
        bind = self.session.bind
        if isinstance(bind, AsyncEngine) and not self.session.in_transaction():
            async with AsyncSession(bind) as reader:
                yield reader
        else:
            yield self.session

    async def screen(
        self, lexical: list[RetrievalHit], dense: list[RetrievalHit], warnings: list[str]
    ) -> tuple[list[RetrievalHit], list[RetrievalHit]]:
        ids = {
            hit.chunk_id
            for hit in (*lexical, *dense)
            if hit.metadata.get("attachment_id") is not None
            or hit.metadata.get("page_number") is not None
        }
        if not ids:
            return lexical, dense
        parses = current_snapshots(ids)
        statement = (
            select(
                Chunk.chunk_id,
                Document.document_id,
                Document.version,
                Chunk.attachment_id,
                Chunk.page_number,
                Chunk.content,
                Source.official_status,
                Source.name,
            )
            .select_from(Chunk)
            .join(Document, Document.id == Chunk.document_id)
            .join(Attachment, Attachment.id == Chunk.attachment_id)
            .join(parses, parses.c.id == Attachment.id)
            .outerjoin(Source, Source.id == Document.source_id)
            .where(
                Chunk.chunk_id.in_(ids),
                Chunk.attachment_snapshot == parses.c.revision,
                Chunk.vector_status == "indexed",
                Attachment.document_id == Document.id,
                Attachment.parse_status.in_(("parsed", "completed")),
                Attachment.ocr_status.in_(("not_required", "success")),
                Attachment.parsed_text.is_not(None),
                Attachment.parsed_text != "",
                Document.final_status == "approved",
                Document.index_status == "indexed",
            )
        )
        async with self._reader() as reader:
            rows = await reader.execute(statement)
            current = {row[0]: tuple(row[1:]) for row in rows}

        def eligible(hit: RetrievalHit) -> bool:
            if hit.chunk_id not in ids:
                return True
            metadata = hit.metadata
            expected = (
                hit.document_id,
                metadata.get("document_version"),
                metadata.get("attachment_id"),
                metadata.get("page_number"),
                hit.content,
                metadata.get("official_status"),
            )
            # A source can be renamed without a document version change. Older
            # hits that do not carry a name cannot replay a cached source label.
            row = current.get(hit.chunk_id, ())
            if "source_name" in metadata:
                return row == (*expected, metadata["source_name"])
            return row[: len(expected)] == expected

        left = [hit for hit in lexical if eligible(hit)]
        right = [hit for hit in dense if eligible(hit)]
        if len(left) != len(lexical) or len(right) != len(dense):
            warnings.append("stale_attachment_excluded")
        return left, right
