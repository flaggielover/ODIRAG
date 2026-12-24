import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.capability_trace import Observation, annotate
from app.config import Settings
from app.llm import AnswerResult
from app.metrics import MetricsRegistry
from app.schemas.chat import QueryTraceResponse
from tests.unit.test_answer_verification import _AlwaysReject, _Raising
from tests.unit.test_chat_grounding import _service
from tests.unit.test_chat_trace_outcomes import QUERY
from tests.unit.test_untrusted_content import BENIGN, _documents


def test_metric_families_and_failure_isolation():
    registry = MetricsRegistry()
    rows = annotate(
        {},
        {"nli": "shadow"},
        registry,
        None,
        {
            "results": [
                {"error": "TimeoutError:SECRET", "latency_ms": 90},
                {"error": "RuntimeError:SECRET", "latency_ms": 0.1},
                {
                    "accepted": False,
                    "agrees_with_primary": False,
                    "latency_ms": 3,
                    "reason": "SECRET",
                },
            ]
        },
    )["capabilities"]
    budget = annotate({}, {}, registry, None, {"skipped": "input_too_large", "input_chars": 24001})
    assert budget["capabilities"][-1]["error"] == "budget"
    assert [r["error"] for r in rows[-3:]] == ["timeout", "exception", None]
    registry.capabilities.record(
        Observation(
            capability="claim_verification",
            mode="shadow",
            executed=True,
            outcome="accepted",
            judge_calls=2,
            tokens=78,
        )
    )
    text = registry.prometheus_payload().decode()
    assert "odirag_judge_calls_total 2.0" in text
    assert 'odirag_shadow_disagreement_total{capability="legacy_verification"} 1.0' in text
    assert 'odirag_capability_latency_seconds_count{capability="nli"' not in text
    assert "odirag_capability_errors_total" in text
    assert "SECRET" not in text + str(rows)


@pytest.mark.parametrize(
    "bad",
    [
        {"capability": "prompt"},
        {"calls": -1},
        {"latency_ms": float("nan")},
        {"prompt": "raw"},
        {"tokens": "5"},
        {"judge_calls": 9},
    ],
)
def test_no_arbitrary_labels_or_text(bad):
    fields = dict(capability="nli", mode="off", outcome="off")
    with pytest.raises(ValidationError):
        Observation(**(fields | bad))


async def test_observability_does_not_control_answers():
    async def answer(active):
        service = await _service(
            AnswerResult(answer=BENIGN, cited_chunk_ids=["chunk-1"]), documents=_documents(BENIGN)
        )
        if active:
            service.capability_modes = Settings(adaptive_retrieval_mode="shadow").runtime_modes()
            service.shadow_verifiers = (_AlwaysReject(), _Raising())
            service.recorder = MetricsRegistry()
        result = await service.answer(QUERY)
        trace = service.repository.trace
        trace.created_at = datetime.now(UTC)
        return (result.answer, result.citations, result.refusal), trace

    (before, old), (after, trace) = await asyncio.gather(answer(False), answer(True))
    assert before == after
    assert not QueryTraceResponse.for_viewer(old, admin=True).capabilities
    user = QueryTraceResponse.for_viewer(trace, admin=False)
    assert not user.capabilities and "capabilities" not in user.evidence_decision_json
    admin = QueryTraceResponse.for_viewer(trace, admin=True)
    assert any(i.disagreement for i in admin.capabilities)
    assert any(i.error == "exception" for i in admin.capabilities)
    assert any(i.capability == "adaptive_retrieval" and not i.executed for i in admin.capabilities)


async def test_failure_trace_includes_skipped_modes():
    service = await _service(
        AnswerResult(answer=BENIGN, cited_chunk_ids=["chunk-1"]), documents=_documents(BENIGN)
    )
    service.capability_modes = Settings().runtime_modes()
    service.answer_verifier = _Raising()
    with pytest.raises(RuntimeError):
        await service.answer(QUERY)
    stage = service.repository.trace.stage_status_json["capabilities"]
    assert len(stage["by_name"]) == 5
    assert all(rows[0]["outcome"] == "off" for rows in stage["by_name"].values())


def test_broken_collector_does_not_drop_rows():
    class Broken:
        @property
        def capabilities(self):
            raise RuntimeError

    assert len(annotate({}, {}, Broken(), None, None)["capabilities"]) == 5


async def test_stage_schema_restricts_visibility_and_unknown_versions():
    service = await _service(
        AnswerResult(answer=BENIGN, cited_chunk_ids=["chunk-1"]), documents=_documents(BENIGN)
    )
    service.capability_modes = Settings().runtime_modes()
    await service.answer(QUERY)
    trace = service.repository.trace
    trace.created_at = datetime.now(UTC)
    assert "capabilities" not in trace.evidence_decision_json
    stage = trace.stage_status_json["capabilities"]
    assert stage["version"] == 1 and stage["status"] == "ok"
    assert set(stage["by_name"]) == set(service.capability_modes)
    for role in (False, True):
        projected = QueryTraceResponse.for_viewer(trace, admin=role)
        assert "capabilities" not in projected.stage_status_json
        assert len(projected.capabilities) == (5 if role else 0)
    stage["version"] = 2
    assert not QueryTraceResponse.for_viewer(trace, admin=True).capabilities
    stage.update(version=1, by_name={"untrusted_content": ["not a row"]})
    assert not QueryTraceResponse.for_viewer(trace, admin=True).capabilities


def test_effective_modes_do_not_claim_execution_of_requested_shadow():
    from app.runtime import build_application_runtime

    registry = MetricsRegistry()
    build_application_runtime(
        Settings(adaptive_retrieval_mode="shadow", untrusted_content_mode="observe"),
        observability_recorder=registry,
    )
    text = registry.prometheus_payload().decode()
    assert 'odirag_capability_state{capability="adaptive_retrieval",mode="off"} 1.0' in text
    assert 'odirag_capability_state{capability="untrusted_content",mode="observe"} 1.0' in text


@pytest.mark.parametrize(
    ("failure", "category"), [(RuntimeError, "exception"), (TimeoutError, "timeout")]
)
@pytest.mark.parametrize("mode", ["observe", "enforce"])
async def test_screening_failure_is_observed_and_reraised(mode, failure, category, monkeypatch):
    now = 0.0
    monkeypatch.setattr("app.services.chat.perf_counter", lambda: now)

    class BrokenScreen:
        active = True

        def screen(self, items):
            nonlocal now
            now += 0.125
            raise failure("SECRET")

    service = await _service(
        AnswerResult(answer=BENIGN, cited_chunk_ids=["chunk-1"]), documents=_documents(BENIGN)
    )
    registry = MetricsRegistry()
    service.recorder = registry
    service.capability_modes = {"untrusted_content": mode}
    service.untrusted_content = BrokenScreen()
    with pytest.raises(failure, match="SECRET"):
        await service.answer(QUERY)
    stage = service.repository.trace.stage_status_json["capabilities"]
    assert len(stage["by_name"]) == 5
    (screen,) = stage["by_name"]["untrusted_content"]
    assert screen["latency_ms"] == 125.0
    labels = {"capability": "untrusted_content", "mode": mode}
    sample = registry.prometheus_registry.get_sample_value
    assert sample("odirag_capability_latency_seconds_count", labels) == 1
    assert sample("odirag_capability_latency_seconds_sum", labels) == 0.125
    assert screen["mode"] == mode
    assert screen["executed"] and screen["calls"] == 1 and screen["characters"] > 0
    assert screen["outcome"] == "unavailable" and screen["error"] == category
    metrics = registry.prometheus_payload().decode()
    assert (
        'odirag_capability_errors_total{capability="untrusted_content",error="'
        + category
        + '"} 1.0'
    ) in metrics
    assert "SECRET" not in str(stage) + metrics


def test_untrusted_record_is_not_relabelled_as_another_capability():
    from app.capability_trace import read_stage

    entry = Observation(capability="nli", mode="off", outcome="off").model_dump()
    assert read_stage({"version": 1, "by_name": {"untrusted_content": [entry]}}) == []


async def test_screening_measurements_stay_in_the_admin_stage():
    from app.rag.untrusted_content import UntrustedContentMode, UntrustedContentPolicy

    service = await _service(
        AnswerResult(answer=BENIGN, cited_chunk_ids=["chunk-1"]), documents=_documents(BENIGN)
    )
    service.capability_modes = {"untrusted_content": "observe"}
    service.untrusted_content = UntrustedContentPolicy(mode=UntrustedContentMode.OBSERVE)
    await service.answer(QUERY)
    trace = service.repository.trace
    row = trace.stage_status_json["capabilities"]["by_name"]["untrusted_content"][0]
    assert row["outcome"] == "screened" and row["characters"] > 0 and row["error"] is None
    evidence = trace.evidence_decision_json["untrusted_content"]
    assert {"elapsed_ms", "input_chars", "error"}.isdisjoint(evidence)
