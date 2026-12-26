"""Successive successful parses must not authenticate each other's evidence."""

import asyncio

import pytest
from sqlalchemy import update

from app.embedding import EmbeddingBatcher
from app.models import Attachment, Chunk
from app.repositories.attachment_evidence import AttachmentEvidence
from tests.integration.test_attachment_evidence import QUERY, SECTIONS, _change, _request, _seed
from tests.integration.test_attachment_read_lifetime import _hit


@pytest.mark.parametrize(
    "revision",
    [
        {"parsed_text": "REVISED CULTURE POLICY"},
        {"parsed_text": "X" * len(QUERY)},
        {"parsed_text": "NEW VERSION\f" + QUERY, "page_count": 2},
        {"parsed_text": QUERY + "\fREVOKED", "page_count": 2},
        {"parser_version": "v2"},
        {"ocr_version": "v2"},
        {"file_hash": "different"},
        {"source_url": "https://example.gov/replaced.pdf"},
    ],
)
async def test_successful_replacement(app, client, auth_headers, revision):
    _, aid = await _seed(app, client, auth_headers)
    first = await _request(client, auth_headers, "chat")
    assert not first["refusal"] and first["citations"]
    await _change(app, update(Attachment).where(Attachment.id == aid).values(**revision))
    body, debug = await asyncio.gather(
        _request(client, auth_headers, "chat"),
        _request(client, auth_headers, mode="hybrid_rerank"),
    )
    assert body["refusal"] and not body["citations"] and QUERY not in body["answer"]
    assert "stale_attachment_excluded" in debug["warnings"]
    for key in SECTIONS:
        assert not any(h["metadata"].get("attachment_id") for h in debug[key])


async def _rebuild(client, headers, doc):
    result = await client.post(f"/api/documents/{doc}/reindex", headers=headers)
    assert result.status_code == 200, result.text


async def test_legacy_rebuild_and_metadata_only_replacement(app, client, auth_headers):
    doc, aid = await _seed(app, client, auth_headers)
    old = await _hit(app, aid)
    await _change(
        app, update(Chunk).where(Chunk.attachment_id == aid).values(attachment_snapshot=None)
    )
    async with app.state.database.session_factory() as reader:
        guard = AttachmentEvidence(reader)
        assert await guard.screen([old], [old], []) == ([], [])
        await _rebuild(client, auth_headers, doc)
        assert await guard.screen([old], [old], []) == ([old], [old])
        await _change(
            app,
            update(Attachment)
            .where(Attachment.id == aid)
            .values(
                attachment_name="🔖附件:一.pdf", parser="甲:乙", parser_version="", ocr_version="1"
            ),
        )
        await _rebuild(client, auth_headers, doc)
        fresh = await _hit(app, aid)
        assert fresh.chunk_id != old.chunk_id
        assert await guard.screen([old, fresh], [fresh, old], []) == ([fresh], [fresh])
        await _change(
            app,
            update(Attachment)
            .where(Attachment.id == aid)
            .values(parser="甲", parser_version="乙:"),
        )
        assert await guard.screen([fresh], [], []) == ([], [])


async def test_parse_changes_while_embedding(app, client, auth_headers, monkeypatch):
    doc, aid = await _seed(app, client, auth_headers)
    old = await _hit(app, aid)
    started, release = asyncio.Event(), asyncio.Event()
    original = EmbeddingBatcher.embed

    async def pause(self, texts):
        started.set()
        await release.wait()
        return await original(self, texts)

    monkeypatch.setattr(EmbeddingBatcher, "embed", pause)
    task = asyncio.create_task(_rebuild(client, auth_headers, doc))
    try:
        await asyncio.wait_for(started.wait(), 5)
        await _change(
            app,
            update(Attachment)
            .where(Attachment.id == aid)
            .values(parsed_text="INTRODUCTION\f" + QUERY, page_count=2),
        )
    finally:
        release.set()
        await task
    blocked = await _request(client, auth_headers, "chat")
    assert blocked["refusal"] and not blocked["citations"]
    await _rebuild(client, auth_headers, doc)
    recovered = await _request(client, auth_headers, "chat")
    assert not recovered["refusal"]
    citations = recovered["citations"]
    assert [c["page"] for c in citations if c["quote"] == QUERY] == [2]
    assert all(c["chunk_id"] != old.chunk_id for c in citations)
    assert all(c["quote"] == {1: "INTRODUCTION", 2: QUERY}[c["page"]] for c in citations)
