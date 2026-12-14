from __future__ import annotations

import asyncio
from dataclasses import replace
from weakref import ref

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


async def test_preview_accounting_is_isolated(app, client, auth_headers):
    await _index(app, client, auth_headers)
    registry = app.state.metrics.prometheus_registry

    def user_stages():
        return {
            str(s.labels): s.value
            for family in registry.collect()
            for s in family.samples
            if s.name
            in (
                "odirag_rag_stage_total",
                "odirag_rag_requests_total",
                "odirag_provider_requests_total",
            )
        }

    before = user_stages()
    [item] = await _ready(client, auth_headers)
    assert user_stages() == before
    assert registry.get_sample_value("odirag_starter_checks_total", {"outcome": "accepted"}) == 1
    assert (
        registry.get_sample_value(
            "odirag_starter_stage_seconds_count", {"stage": "bm25", "outcome": "success"}
        )
        == 1
    )
    await client.post("/api/chat", headers=auth_headers, json={"query": item["query"]})
    assert user_stages() != before


async def test_soft_refresh_and_config_change(app, client, auth_headers):
    await _index(app, client, auth_headers)
    items = await _ready(client, auth_headers)
    cache = app.state.starters
    cache._refresh_at = 0
    async with app.state.database.session_factory() as session:
        page = await cache.read(session)
        assert page.pending and [i.model_dump() for i in page.items] == items
        app.state.settings.retrieval_final_top_k += 1
        assert (await cache.read(session)).items == []
        app.state.settings.answer_provider = "llm"
        assert not (await cache.read(session)).pending


async def test_partial_budget_resumes_at_next_candidate(app, client, auth_headers):
    await _index(app, client, auth_headers)
    cache = app.state.starters
    async with app.state.database.session_factory() as session:
        [candidate] = await candidates(session, app.state.runtime)
    app.state.settings.starter_checks_per_minute = 1
    cache._index = ref(app.state.runtime.bm25_index)
    cache._batch = (candidate, replace(candidate, query=candidate.query + "请引用原文。"))
    await cache._build(cache._batch)
    assert cache._remaining == cache._batch[1:]
    cache._checks[0] -= 61
    await cache._build(cache._remaining)
    assert not cache._remaining and len(cache._items) == 2


@pytest.mark.parametrize(("infra", "attempts"), [(True, 1), (False, 3)])
async def test_local_error_does_not_abort_batch(
    app, client, auth_headers, monkeypatch, infra, attempts
):
    from app.providers import ProviderUnavailableError

    await _index(app, client, auth_headers)
    cache = app.state.starters
    async with app.state.database.session_factory() as session:
        [candidate] = await candidates(session, app.state.runtime)
    cache._index = ref(app.state.runtime.bm25_index)
    cache._batch = (
        replace(candidate, query="无效候选"),
        candidate,
        replace(candidate, query="错误"),
        replace(candidate, query="不再调用"),
    )
    check = cache._check

    async def fail_locally(item):
        if infra:
            raise ProviderUnavailableError("embedding", "offline")
        if item != candidate:
            raise ValueError("invalid candidate")
        return await check(item)

    monkeypatch.setattr(cache, "_check", fail_locally)
    await cache._build(cache._batch)
    assert len(cache._checks) == attempts
    assert bool(cache._items) is not infra


async def test_global_receipts_and_budget(app, client, auth_headers):
    import os
    import uuid

    from app.services.starter_budget import SharedChecks
    from app.services.starters import _receipt, _restore

    url = os.environ.get("ODIRAG_TEST_REDIS_URL")
    if not url:
        pytest.skip("ODIRAG_TEST_REDIS_URL is not set")
    await _index(app, client, auth_headers)
    await _ready(client, auth_headers)
    cache = app.state.starters
    [candidate] = cache._batch
    [item] = cache._items
    first, second = SharedChecks(url, 2), SharedChecks(url, 2)
    first.prefix = second.prefix = f"test:{{{uuid.uuid4().hex}}}:"
    try:
        results = await asyncio.gather(first.claim("a", 1), second.claim("a", 1))
        [token] = [t for status, t in results if status == "claimed"]
        assert any(status == token for status, _ in results)
        assert (await second.claim("b", 1))[0] == "budget"
        await first.finish("a", token, _receipt(candidate, item))
        await second.finish("a", "late", "rejected")
        receipt, _ = await second.claim("a", 1)
        assert item.quote not in receipt
        assert _restore(candidate, receipt) == item
        assert _restore(candidate, receipt + "x") is None
    finally:
        await first.close()
        await second.close()


async def test_deadline_recomputed_on_cache_read_across_midnight(
    app, client, auth_headers, monkeypatch
):
    from datetime import datetime

    class Clock(datetime):
        day_offset = 0

        @classmethod
        def now(cls, tz=None):
            return (
                datetime(2027, 10, 1, tzinfo=tz)
                if cls.day_offset
                else datetime(2027, 9, 30, 23, 59, tzinfo=tz)
            )

    monkeypatch.setattr("app.services.starters.datetime", Clock)
    await _index(app, client, auth_headers)
    [today] = await _ready(client, auth_headers)
    assert "历史" not in today["query"]
    Clock.day_offset = 1
    [past] = await _ready(client, auth_headers)
    assert "历史" in past["query"]
    assert past["chunk_id"] == today["chunk_id"]
