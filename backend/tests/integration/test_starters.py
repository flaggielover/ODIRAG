from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy import update

from app.api.routes.chat import get_chat_service
from app.bm25 import BM25Index
from app.models import Chunk, Document, Source, User
from app.services.starters import candidates, verified


async def _index(app, client, headers) -> int:
    async with app.state.database.session_factory() as session:
        doc = Document(
            document_id="scholarship",
            title="高校奖学金管理办法",
            source_url="https://school.gov/notice",
            source=Source(
                source_key="school",
                name="教育局",
                domain="school.gov",
                homepage_url="https://school.gov",
            ),
            content="# 申报期限\n\n奖学金申报截止日期为2027年9月30日。",
            final_status="approved",
        )
        session.add(doc)
        await session.commit()
        doc_id = doc.id
    response = await client.post(f"/api/documents/{doc_id}/reindex", headers=headers)
    assert response.status_code == 200
    return doc_id


async def _ready(client, headers):
    async with asyncio.timeout(5):
        while True:
            response = await client.get("/api/chat/starters", headers=headers)
            assert response.status_code == 200
            assert "no-store" in response.headers["cache-control"]
            if not response.json()["pending"]:
                return response.json()["items"]
            await asyncio.sleep(0.01)


async def test_actual_chat_citation_reuse_and_reindex(app, client, auth_headers):
    assert not await _ready(client, auth_headers)
    doc_id = await _index(app, client, auth_headers)
    [item] = await _ready(client, auth_headers)
    assert item["version"] == 1 and item["document_id"] == doc_id
    assert "2027" not in item["query"] and item["title"] not in item["query"]
    assert (await client.get("/api/chat/traces", headers=auth_headers)).json() == []
    for _ in range(3):
        assert await _ready(client, auth_headers) == [item]
    assert len(app.state.starters._checks) == 1
    answer = (
        await client.post("/api/chat", headers=auth_headers, json={"query": item["query"]})
    ).json()
    assert not answer["refusal"] and "2027年9月30日" in answer["answer"]
    assert answer["citations"][0]["chunk_id"] == item["chunk_id"]
    assert answer["citations"][0]["quote"] == item["quote"]
    path = f"/api/documents/{doc_id}"
    edit = await client.put(path, headers=auth_headers, json={"title": "研究生奖学金管理办法"})
    assert edit.status_code == 200
    assert not await _ready(client, auth_headers)
    assert (await client.post(path + "/reindex", headers=auth_headers)).status_code == 200
    [new] = await _ready(client, auth_headers)
    assert new["version"] == 2 and new["chunk_id"] != item["chunk_id"]


@pytest.mark.parametrize("change", ["approval", "version", "source", "chunk", "vector", "bm25"])
async def test_cannot_serve_stale_cache(app, client, auth_headers, change):
    await _index(app, client, auth_headers)
    [item] = await _ready(client, auth_headers)
    runtime = app.state.runtime
    if change == "vector":
        await runtime.vector_store.delete([item["chunk_id"]])
    elif change == "bm25":
        runtime.bm25_index = BM25Index()
    else:
        async with app.state.database.session_factory() as session:
            await session.execute(
                {
                    "approval": update(Document).values(final_status="rejected"),
                    "version": update(Document).values(version=2),
                    "source": update(Source).values(enabled=False),
                    "chunk": update(Chunk).values(vector_status="stale"),
                }[change]
            )
            await session.commit()
    assert not await _ready(client, auth_headers)


async def test_cached_questions_require_current_document_access(app, client, auth_headers):
    await _index(app, client, auth_headers)
    assert await _ready(client, auth_headers)
    assert (await client.get("/api/chat/starters")).status_code == 401
    async with app.state.database.session_factory() as session:
        await session.execute(update(User).values(is_superuser=False))
        await session.commit()
    assert (await client.get("/api/chat/starters", headers=auth_headers)).status_code == 403


async def test_budget_and_invalid_citations_fail_closed(app, client, auth_headers):
    app.state.settings.starter_checks_per_minute = 1
    await _index(app, client, auth_headers)
    assert await _ready(client, auth_headers)
    async with app.state.database.session_factory() as session:
        runtime = app.state.runtime
        [candidate] = await candidates(session, runtime)
        service = get_chat_service(session, app.state.settings, runtime)
        result = await service.preview(candidate.query)
        [citation] = result.citations
        assert await verified(candidate, result, service)
        for invalid in [
            replace(result, citations=()),
            replace(result, answer_support_validated=False),
            replace(result, answer="without evidence"),
            replace(result, citations=(replace(citation, quote="unrelated"),)),
            replace(result, citations=(replace(citation, chunk_id="wrong"),)),
        ]:
            assert await verified(candidate, invalid, service) is None
    app.state.starters._expires = 0
    assert not await _ready(client, auth_headers)
    assert len(app.state.starters._checks) == 1
