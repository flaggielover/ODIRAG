"""Phase 1 (P2-2): every chat request leaves a diagnosable trace.

Covers the label-free failure taxonomy per stage, error traces for raised
exceptions, secret hygiene, and that persistence failures never mask the
original exception.
"""

from __future__ import annotations

import pytest

from app.llm import AnswerResult
from app.providers import ProviderResponseError
from tests.unit.test_chat_grounding import _service

QUERY = "软件企业有哪些研发支持措施？"


@pytest.mark.asyncio
async def test_answered_request_records_every_stage() -> None:
    service = await _service(
        AnswerResult(answer="软件企业研发投入可以申请资金补助。", cited_chunk_ids=["chunk-1"])
    )

    answer = await service.answer(QUERY)

    assert not answer.refusal
    trace = service.repository.trace
    assert trace.outcome == "answered"
    assert trace.failure_stage is None
    assert trace.failure_category is None
    assert trace.failure_reason is None
    statuses = {stage: entry["status"] for stage, entry in trace.stage_status_json.items()}
    assert statuses == {
        "routing": "ok",
        "retrieval": "ok",
        "rerank": "skipped",
        "evidence_gate": "ok",
        "evidence_selection": "ok",
        "generation": "ok",
        "citation_validation": "ok",
        "output_safety": "ok",
        "answer_validation": "ok",
    }
    assert trace.stage_status_json["rerank"]["reason"] == "rerank_provider_disabled"
    assert trace.stage_status_json["answer_validation"]["verifier"] == "lexical-constraint-v1"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("result", "stage", "category", "reason"),
    [
        (
            AnswerResult(answer="x", cited_chunk_ids=["missing"]),
            "citation_validation",
            "citation_error",
            "model_citation_invalid",
        ),
        (
            AnswerResult(
                answer="软件企业研发投入可以申请资金补助。![x](//a.example/p)",
                cited_chunk_ids=["chunk-1"],
            ),
            "output_safety",
            "unsafe_output",
            "unsafe_model_output",
        ),
        (
            AnswerResult(
                answer="软件企业研发投入可以申请资金补助500万元。",
                cited_chunk_ids=["chunk-1"],
            ),
            "answer_validation",
            "answer_validation_rejected",
            "answer_contains_unsupported_exact_values",
        ),
        (
            AnswerResult(
                answer="证据不足",
                cited_chunk_ids=[],
                refusal=True,
                refusal_reason="模型认为证据不足",
            ),
            "generation",
            "model_refusal",
            "model_refusal",
        ),
    ],
)
async def test_refusals_are_classified_by_stopping_stage(
    result: AnswerResult, stage: str, category: str, reason: str
) -> None:
    service = await _service(result)

    answer = await service.answer(QUERY)

    assert answer.refusal
    trace = service.repository.trace
    assert trace.outcome == "refused"
    assert trace.failure_stage == stage
    assert trace.failure_category == category
    assert trace.failure_reason == reason
    assert trace.stage_status_json[stage]["status"] == "refused"
    # Stages after the stopping stage were never run and are not reported.
    order = [
        "generation",
        "citation_validation",
        "output_safety",
        "answer_validation",
    ]
    for later in order[order.index(stage) + 1 :]:
        assert later not in trace.stage_status_json


@pytest.mark.asyncio
async def test_evidence_gate_refusal_distinguishes_empty_retrieval() -> None:
    service = await _service(AnswerResult(answer="unused", cited_chunk_ids=["chunk-1"]))

    answer = await service.answer("火星地表是否已经发现活体恐龙？")

    assert answer.refusal
    trace = service.repository.trace
    assert trace.failure_stage == "evidence_gate"
    expected = "retrieval_empty" if not trace.final_context_json else "insufficient_evidence"
    assert trace.failure_category == expected
    assert service.orchestrator.calls == 0


@pytest.mark.asyncio
async def test_invalid_model_output_is_a_generation_error() -> None:
    service = await _service(AnswerResult(answer="unused", cited_chunk_ids=["chunk-1"]))

    async def invalid_output(**_kwargs):
        raise ProviderResponseError("direct_llm", "invalid structured output")

    service.orchestrator.generate_answer = invalid_output
    answer = await service.answer(QUERY)

    assert answer.refusal_reasons == ("model_output_invalid",)
    trace = service.repository.trace
    assert trace.failure_stage == "generation"
    assert trace.failure_category == "generation_error"
    assert trace.stage_status_json["generation"]["error_type"] == "ProviderResponseError"


@pytest.mark.asyncio
async def test_retrieval_exception_is_traced_without_secret_material() -> None:
    service = await _service(AnswerResult(answer="unused", cited_chunk_ids=["chunk-1"]))
    secret = "sk-live-THIS-MUST-NOT-LEAK postgresql://admin:hunter2@db/odirag"

    async def broken_search(*_args, **_kwargs):
        raise RuntimeError(secret)

    service.retrieval_engine.search = broken_search

    with pytest.raises(RuntimeError):
        await service.answer(QUERY, request_id="req-retrieval")

    trace = service.repository.trace
    assert trace is not None
    assert trace.outcome == "error"
    assert trace.failure_stage == "retrieval"
    assert trace.failure_category == "runtime_exception"
    assert trace.failure_reason == "RuntimeError:unexpected"
    assert trace.stage_status_json["routing"]["status"] == "ok"
    assert trace.stage_status_json["retrieval"]["status"] == "error"
    assert trace.final_context_json == []
    serialised = repr(
        (
            trace.stage_status_json,
            trace.evidence_decision_json,
            trace.failure_reason,
            trace.prompt_snapshot_json,
            trace.token_usage_json,
        )
    )
    assert "hunter2" not in serialised
    assert "THIS-MUST-NOT-LEAK" not in serialised


@pytest.mark.asyncio
async def test_failure_trace_persistence_errors_never_mask_the_original() -> None:
    service = await _service(AnswerResult(answer="unused", cited_chunk_ids=["chunk-1"]))

    async def broken_search(*_args, **_kwargs):
        raise TimeoutError("upstream timed out")

    async def broken_add_trace(_trace):
        raise ConnectionError("database unavailable")

    service.retrieval_engine.search = broken_search
    service.repository.add_trace = broken_add_trace

    with pytest.raises(TimeoutError, match="upstream timed out"):
        await service.answer(QUERY)


@pytest.mark.asyncio
async def test_success_persistence_failure_is_retried_as_error_trace() -> None:
    service = await _service(
        AnswerResult(answer="软件企业研发投入可以申请资金补助。", cited_chunk_ids=["chunk-1"])
    )
    repository = service.repository
    original_add = repository.add_trace
    calls = {"add": 0, "rollback": 0}

    async def flaky_add(trace):
        calls["add"] += 1
        if calls["add"] == 1:
            raise ConnectionError("transient")
        return await original_add(trace)

    async def rollback() -> None:
        calls["rollback"] += 1

    repository.add_trace = flaky_add
    repository.rollback = rollback

    with pytest.raises(ConnectionError):
        await service.answer(QUERY)

    assert calls == {"add": 2, "rollback": 1}
    assert repository.trace.outcome == "error"
    assert repository.trace.failure_stage == "persistence"
    assert repository.trace.failure_category == "runtime_exception"
