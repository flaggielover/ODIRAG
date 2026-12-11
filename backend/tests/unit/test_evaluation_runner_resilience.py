"""P1-6: concurrency, timeout, retry, checkpoint and resume in the evaluation runner."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.evaluation import (
    ChatResult,
    EvaluationCase,
    EvaluationRunner,
    RetrievalResult,
    RetrievedItem,
)
from app.evaluation.runner import (
    EvaluationQuestionResult,
    question_result_from_json,
    question_result_to_json,
)


def _case(index: int) -> EvaluationCase:
    return EvaluationCase(
        question_id=f"q{index}",
        question=f"question {index}",
        expected_document_ids=frozenset({f"d{index}"}),
        expected_chunk_ids=frozenset({f"c{index}"}),
        expected_answer_points=frozenset({"p"}),
        expected_citation_ids=frozenset({f"c{index}"}),
    )


async def _retrieve(case: EvaluationCase) -> RetrievalResult:
    index = case.question_id[1:]
    return RetrievalResult(
        items=(RetrievedItem(f"d{index}", f"c{index}", 0.9),),
        latency_ms=1.0,
        trace={"mode": "hybrid", "nested": {"ids": {"b", "a"}}},
    )


async def _chat(case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult:
    return ChatResult(
        answer="answer",
        cited_chunk_ids=frozenset({retrieval.items[0].chunk_id}),
        cited_document_ids=frozenset({retrieval.items[0].document_id}),
        covered_answer_points=frozenset({"p"}),
        latency_ms=2.0,
        metadata={"outcome": "answered"},
        grounding_validated=True,
    )


@pytest.mark.asyncio
async def test_concurrency_limit_is_respected_and_order_is_preserved() -> None:
    active = 0
    peak = 0

    async def slow_retrieve(case: EvaluationCase) -> RetrievalResult:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return await _retrieve(case)

    cases = [_case(i) for i in range(9)]
    result = await EvaluationRunner(slow_retrieve, _chat, concurrency=3).run(cases)

    assert peak == 3
    assert [q.case.question_id for q in result.questions] == [c.question_id for c in cases]
    assert result.aggregate.chunk_hit_rate == 1.0


@pytest.mark.asyncio
async def test_timeout_fails_only_the_slow_case() -> None:
    async def maybe_hang(case: EvaluationCase) -> RetrievalResult:
        if case.question_id == "q1":
            await asyncio.sleep(5)
        return await _retrieve(case)

    result = await EvaluationRunner(maybe_hang, _chat, case_timeout_seconds=0.05).run(
        [_case(0), _case(1), _case(2)]
    )

    errors = {q.case.question_id: q.error for q in result.questions}
    assert errors == {"q0": None, "q1": "TimeoutError:timeout", "q2": None}
    assert result.aggregate.evaluation_error_count == 1


@pytest.mark.asyncio
async def test_transient_errors_are_retried_with_attempt_count() -> None:
    calls = 0

    async def flaky(case: EvaluationCase) -> RetrievalResult:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise ConnectionError("connection reset by https://secret-host/?key=abc")
        return await _retrieve(case)

    result = await EvaluationRunner(flaky, _chat, max_attempts=3, retry_backoff_seconds=0.0).run(
        [_case(0)]
    )

    question = result.questions[0]
    assert question.error is None
    assert question.attempts == 3


@pytest.mark.asyncio
async def test_retry_budget_exhaustion_records_sanitized_error() -> None:
    async def always_down(_case: EvaluationCase) -> RetrievalResult:
        raise ConnectionError("connection reset by https://secret-host/?key=abc")

    result = await EvaluationRunner(
        always_down, _chat, max_attempts=2, retry_backoff_seconds=0.0
    ).run([_case(0)])

    question = result.questions[0]
    assert question.attempts == 2
    assert question.error == "ConnectionError:transport"
    assert "secret-host" not in json.dumps(question_result_to_json(question))


@pytest.mark.asyncio
async def test_non_transient_errors_are_not_retried() -> None:
    calls = 0

    async def broken(_case: EvaluationCase) -> RetrievalResult:
        nonlocal calls
        calls += 1
        raise ValueError("bad fixture")

    result = await EvaluationRunner(broken, _chat, max_attempts=5, retry_backoff_seconds=0.0).run(
        [_case(0)]
    )

    assert calls == 1
    assert result.questions[0].attempts == 1


@pytest.mark.asyncio
async def test_checkpoint_callback_and_resume_skip_completed_cases() -> None:
    checkpoints: dict[str, dict[str, object]] = {}

    async def on_result(result: EvaluationQuestionResult) -> None:
        checkpoints[result.case.question_id] = question_result_to_json(result)

    cases = [_case(i) for i in range(4)]
    first = await EvaluationRunner(_retrieve, _chat, on_result=on_result, concurrency=2).run(
        cases[:2]
    )
    assert set(checkpoints) == {"q0", "q1"}

    # Round-trip through JSON exactly as the database checkpoint does.
    restored = {
        case.question_id: question_result_from_json(
            case, json.loads(json.dumps(checkpoints[case.question_id]))
        )
        for case in cases[:2]
    }
    executed: list[str] = []

    async def tracking_retrieve(case: EvaluationCase) -> RetrievalResult:
        executed.append(case.question_id)
        return await _retrieve(case)

    resumed = await EvaluationRunner(tracking_retrieve, _chat, on_result=on_result).run(
        cases, completed=restored
    )

    assert executed == ["q2", "q3"]
    assert set(checkpoints) == {"q0", "q1", "q2", "q3"}
    assert resumed.questions[0].sample == first.questions[0].sample
    assert resumed.questions[0].metrics == first.questions[0].metrics
    resumed_retrieval = resumed.questions[0].retrieval
    first_retrieval = first.questions[0].retrieval
    assert resumed_retrieval is not None and first_retrieval is not None
    assert resumed_retrieval.items == first_retrieval.items
    # Traces are persisted as JSON, so sets become sorted lists.
    assert resumed_retrieval.trace == {"mode": "hybrid", "nested": {"ids": ["a", "b"]}}
    assert resumed.questions[0].chat == first.questions[0].chat
    assert resumed.aggregate.chunk_hit_rate == 1.0


def test_runner_rejects_invalid_limits() -> None:
    with pytest.raises(ValueError):
        EvaluationRunner(_retrieve, _chat, concurrency=0)
    with pytest.raises(ValueError):
        EvaluationRunner(_retrieve, _chat, max_attempts=0)


def _provider_error(cause: BaseException | None) -> Exception:
    from app.providers import ProviderUnavailableError

    error = ProviderUnavailableError("remote_embedding", "wrapped")
    error.__cause__ = cause
    return error


def _http_status(status: int) -> BaseException:
    import httpx

    request = httpx.Request("POST", "https://provider.invalid/v1/embeddings")
    return httpx.HTTPStatusError(
        "status", request=request, response=httpx.Response(status, request=request)
    )


def _transport_timeout() -> BaseException:
    import httpx

    return httpx.ConnectTimeout(
        "timed out", request=httpx.Request("POST", "https://provider.invalid/")
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("make_error", "expected_calls"),
    [
        # Providers wrap transport failures and HTTP errors in
        # ProviderUnavailableError (a RuntimeError): retried by cause.
        (lambda: _provider_error(_transport_timeout()), 3),
        (lambda: _provider_error(_http_status(503)), 3),
        (lambda: _provider_error(_http_status(429)), 3),
        (lambda: _provider_error(ConnectionError("reset")), 3),
        # Permanent: bad credentials, bad request, missing configuration.
        (lambda: _provider_error(_http_status(401)), 1),
        (lambda: _provider_error(_http_status(400)), 1),
        (lambda: _provider_error(None), 1),
    ],
)
async def test_wrapped_provider_failures_are_retried_only_when_transient(
    make_error: object, expected_calls: int
) -> None:
    calls = 0

    async def failing(_case: EvaluationCase) -> RetrievalResult:
        nonlocal calls
        calls += 1
        raise make_error()  # type: ignore[operator]

    result = await EvaluationRunner(failing, _chat, max_attempts=3, retry_backoff_seconds=0.0).run(
        [_case(0)]
    )

    assert calls == expected_calls
    assert result.questions[0].attempts == expected_calls
