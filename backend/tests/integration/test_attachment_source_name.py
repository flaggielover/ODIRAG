"""Cached attachment citations must reflect the source name at the eligibility read."""

from dataclasses import replace

from sqlalchemy import event, select, update

from app.models import Document, Source
from app.repositories.attachment_evidence import AttachmentEvidence
from tests.integration.test_attachment_evidence import QUERY, SECTIONS, _change, _request, _seed
from tests.integration.test_attachment_read_lifetime import _hit
from tests.integration.test_attachment_snapshot import _rebuild


async def test_source_rename_excludes_old_channel_metadata_until_refresh(app, client, auth_headers):
    doc, aid = await _seed(app, client, auth_headers)
    first = await _request(client, auth_headers, "chat")
    assert not first["refusal"] and first["citations"][0]["source"] == "Fixture"
    async with app.state.database.session_factory() as session:
        source_id = await session.scalar(select(Source.id).where(Source.source_key == "fixture"))
    response = await client.put(
        f"/api/sources/{source_id}", headers=auth_headers, json={"name": "Updated agency"}
    )
    assert response.status_code == 200 and response.json()["name"] == "Updated agency"
    blocked = await _request(client, auth_headers, "chat")
    assert blocked["refusal"] and not blocked["citations"] and QUERY not in blocked["answer"]
    for mode in ("bm25", "vector", "hybrid", "hybrid_rerank"):
        debug = await _request(client, auth_headers, mode=mode)
        assert "stale_attachment_excluded" in debug["warnings"]
        for key in SECTIONS:
            assert not any(hit["metadata"].get("attachment_id") == aid for hit in debug[key])
    await _rebuild(client, auth_headers, doc)
    fresh = await _request(client, auth_headers, "chat")
    assert not fresh["refusal"] and fresh["citations"][0]["source"] == "Updated agency"
    assert fresh["citations"][0]["page"] == 1


async def test_channel_scoped_name_checks_share_one_read(app, client, auth_headers):
    _, aid = await _seed(app, client, auth_headers)
    hit = await _hit(app, aid)
    fresh = replace(hit, metadata={**hit.metadata, "source_name": "Fixture"})
    stale = replace(hit, metadata={**hit.metadata, "source_name": "Former agency"})
    body = replace(hit, chunk_id="body", metadata={"source_name": "Other"})
    reads = []
    checkouts = []
    engine = app.state.database.async_engine.sync_engine

    def checkout(*args):
        checkouts.append(1)

    def listener(*args):
        reads.append(1)

    async with app.state.database.session_factory() as session:
        guard = AttachmentEvidence(session)
        event.listen(engine, "before_cursor_execute", listener)
        event.listen(engine.pool, "checkout", checkout)
        try:
            assert await guard.screen([body], [], []) == ([body], [])
            assert reads == checkouts == []
            warnings = []
            assert await guard.screen([body, stale, fresh], [fresh, stale], warnings) == (
                [body, fresh],
                [fresh],
            )
            assert reads == checkouts == [1]
            assert warnings == ["stale_attachment_excluded"]
        finally:
            event.remove(engine, "before_cursor_execute", listener)
            event.remove(engine.pool, "checkout", checkout)


async def test_missing_source_does_not_validate_stale_name(app, client, auth_headers):
    doc, aid = await _seed(app, client, auth_headers)
    await _change(app, update(Document).where(Document.id == doc).values(source_id=None))
    await _rebuild(client, auth_headers, doc)
    hit = await _hit(app, aid)
    metadata = {k: v for k, v in hit.metadata.items() if k != "official_status"}
    unknown = replace(hit, metadata=metadata)
    stale = replace(hit, metadata={**metadata, "source_name": "Fixture"})
    async with app.state.database.session_factory() as session:
        guard = AttachmentEvidence(session)
        assert await guard.screen([unknown], [unknown], []) == ([unknown], [unknown])
        assert await guard.screen([unknown, stale], [stale], []) == ([unknown], [])
