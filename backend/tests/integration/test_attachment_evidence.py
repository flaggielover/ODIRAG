"""A cached attachment must still be eligible before retrieval can use it."""

import asyncio

import pytest
from sqlalchemy import delete, update

from app.models import Attachment, Chunk, Document, Source

QUERY = "ODIRAG RESEARCH REPORT"
SECTIONS = ("bm25_results", "vector_results", "fusion_results", "rerank_results", "hits")


async def _seed(app, client, headers):
    async with app.state.database.session_factory() as session:
        doc = Document(
            document_id="report",
            source=Source(
                source_key="fixture",
                name="Fixture",
                domain="example.gov",
                homepage_url="https://example.gov/",
                official_status="official",
            ),
            title="Public record",
            source_url="https://example.gov/report",
            content="Transport policy",
            word_count=16,
            final_status="approved",
        )
        session.add(doc)
        await session.flush()
        item = Attachment(
            document_id=doc.id,
            attachment_name="report.pdf",
            source_url="https://example.gov/report.pdf",
            parse_status="parsed",
            parsed_text=QUERY,
            page_count=1,
            ocr_status="success",
            download_status="completed",
        )
        session.add(item)
        await session.flush()
        ids = doc.id, item.id
        await session.commit()
    response = await client.post(f"/api/documents/{ids[0]}/reindex", headers=headers)
    assert response.status_code == 200, response.text
    return ids


async def _request(client, headers, route="search/debug", **kwargs):
    result = await client.post("/api/" + route, headers=headers, json={"query": QUERY, **kwargs})
    assert result.status_code == 200, result.text
    return result.json()


async def _change(app, stmt):
    async with app.state.database.session_factory() as session:
        await session.execute(stmt)
        await session.commit()


async def test_eligibility_changes_without_reloading_indexes(app, client, auth_headers):
    _, aid = await _seed(app, client, auth_headers)
    original = await _request(client, auth_headers, "chat")
    assert not original["refusal"] and any(c["page"] == 1 for c in original["citations"])
    stmt = update(Attachment).where(Attachment.id == aid)
    await _change(app, stmt.values(parse_status="partial", ocr_status="partial"))
    responses = await asyncio.gather(
        *(
            _request(client, auth_headers, mode=mode)
            for mode in ("bm25", "vector", "hybrid", "hybrid_rerank")
        )
    )
    for body in responses:
        assert "stale_attachment_excluded" in body["warnings"]
        for key in SECTIONS:
            assert not any(h["metadata"].get("attachment_id") for h in body[key])
    assert any(h["content"] == "Transport policy" for h in responses[1]["hits"])
    blocked = await _request(client, auth_headers, "chat")
    assert blocked["refusal"] and not blocked["citations"] and QUERY not in blocked["answer"]
    await _change(app, stmt.values(parse_status="parsed", ocr_status="success"))
    restored = await _request(client, auth_headers, "chat")
    assert restored["citations"] == original["citations"]


@pytest.mark.parametrize(
    "case",
    [
        "legacy",
        "failed",
        "orphan",
        "removed",
        "revoked",
        "index_failed",
        "version",
        "content",
        "page",
        "empty",
    ],
)
async def test_stale_snapshot_excluded_before_rerank(app, client, auth_headers, case):
    doc, aid = await _seed(app, client, auth_headers)
    attachment = update(Attachment).where(Attachment.id == aid)
    record = update(Document).where(Document.id == doc)
    chunks = update(Chunk).where(Chunk.attachment_id == aid)
    stmt = {
        "legacy": attachment.values(ocr_status="partial"),
        "failed": attachment.values(parse_status="failed"),
        "orphan": delete(Chunk).where(Chunk.attachment_id == aid),
        "removed": delete(Attachment).where(Attachment.id == aid),
        "revoked": record.values(final_status="rejected"),
        "index_failed": record.values(index_status="failed"),
        "version": record.values(version=2),
        "content": chunks.values(content="changed"),
        "page": chunks.values(page_number=2),
        "empty": attachment.values(parsed_text=""),
    }[case]
    await _change(app, stmt)
    body = await _request(client, auth_headers)
    for key in SECTIONS:
        assert not any(QUERY in h["content"] for h in body[key])
