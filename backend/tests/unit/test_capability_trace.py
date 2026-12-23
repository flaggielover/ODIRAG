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
    assert len(service.repository.trace.evidence_decision_json["capabilities"]) == 5


def test_broken_collector_does_not_drop_rows():
    class Broken:
        @property
        def capabilities(self):
            raise RuntimeError

    assert len(annotate({}, {}, Broken(), None, None)["capabilities"]) == 5
