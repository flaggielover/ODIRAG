from unittest.mock import AsyncMock, Mock

import pytest

from app.repositories.attachment_evidence import AttachmentEvidence
from app.retrieval import RetrievalEngine, RetrievalHit


def _hit(key, **metadata):
    return RetrievalHit(
        key, "doc", "excerpt", "report", "https://example.gov/", 1.0, metadata=metadata
    )


async def test_body_does_not_require_sql_and_channels_share_a_read():
    session = AsyncMock()
    guard = AttachmentEvidence(session)
    body = _hit("body", attachment_id=None, page_number=None)
    assert await guard.screen([body], [], []) == ([body], [])
    session.execute.assert_not_awaited()
    good = _hit("good", document_version=2, attachment_id=7, page_number=3)
    stale = _hit("old", document_version=1, attachment_id=7, page_number=1)
    missing = _hit("good", document_version=2, page_number=3)
    session.execute.return_value = [("good", "doc", 2, 7, 3, "excerpt", None)]
    warnings = []
    assert await guard.screen([good, stale, body], [body, missing, good], warnings) == (
        [good, body],
        [body, good],
    )
    session.execute.assert_awaited_once()
    assert warnings == ["stale_attachment_excluded"]


async def test_database_failure_stops_before_reranking():
    session = AsyncMock()
    session.execute.side_effect = ConnectionError("offline")
    bm25 = Mock()
    bm25.search.return_value = [_hit("stale", attachment_id=7)]
    embedding = AsyncMock()
    embedding.embed_query.return_value = [1.0]
    vector = AsyncMock()
    vector.search.return_value = []
    rerank = AsyncMock()
    engine = RetrievalEngine(
        bm25_index=bm25,
        embedding_provider=embedding,
        vector_store=vector,
        rerank_provider=rerank,
        attachment_evidence=AttachmentEvidence(session),
    )
    with pytest.raises(ConnectionError, match="offline"):
        await engine.search("report")
    session.execute.assert_awaited_once()
    rerank.rerank.assert_not_called()
