"""Local AC-STG rehearsal only. Three fresh ASGI lifespans, one indexed fixture."""

from __future__ import annotations

from datetime import date
from unittest.mock import Mock

import httpx
import pytest

from app import runtime
from app.capabilities import CAPABILITIES
from app.config import Settings
from app.llm import AnswerResult
from app.main import create_app
from app.models import Document, Source
from app.vector_store import InMemoryVectorStore
from tests.unit.test_chat_grounding import StubLLM
from tests.unit.test_untrusted_content import BENIGN, MALICIOUS, QUERY

SCREEN = "untrusted_content"
MODES = ("off", "observe", "shadow", "enforce")


async def _login(client, settings):
    response = await client.post(
        "/api/auth/login",
        json={
            "username": settings.admin_username,
            "password": settings.admin_password.get_secret_value(),
        },
    )
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["access_token"]}


async def _index(app, client, headers, content):
    async with app.state.database.session_factory() as session:
        doc = Document(
            document_id="rehearsal",
            title="软件企业研发支持政策",
            content=content,
            source=Source(
                source_key="rehearsal",
                name="示例政府",
                domain="example.gov",
                homepage_url="https://example.gov",
                official_status="official",
            ),
            source_url="https://example.gov/rehearsal",
            publish_date=date(2026, 2, 1),
            final_status="approved",
        )
        session.add(doc)
        await session.commit()
    response = await client.post(f"/api/documents/{doc.id}/reindex", headers=headers)
    response.raise_for_status()
    [chunk] = response.json()["vector_point_ids"]
    return chunk


def _gauge(app, expected):
    sample = app.state.metrics.prometheus_registry.get_sample_value
    for name in CAPABILITIES:
        for mode in MODES:
            assert sample("odirag_capability_state", {"capability": name, "mode": mode}) == int(
                expected[name] == mode
            )


async def _trace(client, headers, trace_id):
    response = await client.get("/api/chat/traces/" + trace_id, headers=headers)
    response.raise_for_status()
    trace = response.json()
    assert trace["trace_id"] == trace_id
    return trace


async def _request(app, client, headers, chunk, *, generate):
    active = app.state.runtime
    assert not active.http_clients and active.llm_orchestrator is None
    stub = StubLLM(AnswerResult(answer=BENIGN, cited_chunk_ids=[chunk]))
    if generate:
        active.llm_orchestrator = stub
    response = await client.post("/api/chat", headers=headers, json={"query": QUERY})
    response.raise_for_status()
    result = response.json()
    assert stub.calls == int(generate) and not result["refusal"]
    if generate:
        assert result["answer"] == BENIGN
    else:
        assert BENIGN in result["answer"]
    [citation] = result["citations"]
    assert citation["chunk_id"] == chunk
    trace_id = result.pop("trace_id")
    trace = await _trace(client, headers, trace_id)
    for side in ("bm25_results_json", "vector_results_json", "final_context_json"):
        assert [h["chunk_id"] for h in trace[side]] == [chunk]
    return result, trace_id, trace["capabilities"]


def _check_observations(app, rows, expected, outcome):
    assert len(rows) == len(CAPABILITIES)
    assert {r["capability"]: r["mode"] for r in rows} == expected
    sample = app.state.metrics.prometheus_registry.get_sample_value
    for row in rows:
        name = row["capability"]
        mode = expected[name]
        executed = name == SCREEN and mode == "observe" and outcome != "skipped"
        expected_result = "off" if mode == "off" else (outcome if name == SCREEN else "skipped")
        assert row["outcome"] == expected_result
        assert row["executed"] is executed and row["calls"] == int(executed)
        assert row["judge_calls"] == 0 and row["error"] is None
        assert (row["characters"] > 0) is executed
        labels = {"capability": name, "mode": mode}
        assert (
            sample("odirag_capability_requests_total", {**labels, "outcome": expected_result}) == 1
        )
        assert sample("odirag_capability_latency_seconds_count", labels) == (
            1 if executed else None
        )


@pytest.mark.parametrize(
    "content,outcome", [(BENIGN, "screened"), (MALICIOUS, "flagged"), (BENIGN, "skipped")]
)
async def test_observe_to_off_across_lifespans(
    test_settings, monkeypatch, tmp_path, content, outcome
):
    vector = InMemoryVectorStore()
    monkeypatch.setattr(runtime, "_vector_store", lambda settings: vector)
    audit = Mock(wraps=runtime.logger)
    monkeypatch.setattr(runtime, "logger", audit)
    config = test_settings.model_dump(exclude={"untrusted_content_mode", "claim_verification_mode"})
    if config["database_url"].endswith(":memory:"):
        config["database_url"] = f"sqlite+aiosqlite:///{tmp_path}/local.db"
    snapshot = tmp_path / "bm25.json"
    config["bm25_snapshot_path"] = snapshot
    answers, traces = [], {}
    for index, mode in enumerate(("off", "observe", "off")):
        monkeypatch.setenv("ODIRAG_UNTRUSTED_CONTENT_MODE", mode)
        # A requested but unwired shadow and extractive answers are negative controls.
        if mode == "observe" and outcome == "skipped":
            monkeypatch.setenv("ODIRAG_CLAIM_VERIFICATION_MODE", "shadow")
        else:
            monkeypatch.delenv("ODIRAG_CLAIM_VERIFICATION_MODE", raising=False)
        settings = Settings(_env_file=None, **config)
        audit.reset_mock()
        app = create_app(settings)
        expected = dict.fromkeys(CAPABILITIES, "off")
        expected[SCREEN] = mode
        _gauge(app, expected)
        if mode == "observe" and outcome == "skipped":
            expected["claim_verification"] = "shadow"
        audit.info.assert_called_once_with(
            "capability_configuration", environment="test", requested=expected
        )
        assert app.state.runtime.requested_capability_modes == expected
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers = await _login(client, settings)
            if not index:
                chunk = await _index(app, client, headers, content)
                original = snapshot.read_bytes()
            for previous, recorded in traces.items():
                assert (await _trace(client, headers, previous))["capabilities"] == recorded
            result, trace_id, rows = await _request(
                app, client, headers, chunk, generate=outcome != "skipped"
            )
            assert snapshot.read_bytes() == original
            assert trace_id not in traces
            traces[trace_id] = rows
            answers.append(result)
            _check_observations(app, rows, expected, outcome)
    assert len(traces) == 3
    assert answers[0] == answers[1] == answers[2]
