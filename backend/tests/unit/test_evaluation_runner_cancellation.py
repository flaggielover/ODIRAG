"""Phase 1.5 reverse review: failure propagation in the evaluation runner.

These tests were written against the Phase 1 runner and failed there:

* a checkpoint failure left the other in-flight cases running in the
  background (``asyncio.gather`` does not cancel siblings), so they kept
  calling the pipeline and writing checkpoints after the run was marked failed;
* Celery's ``SoftTimeLimitExceeded`` was caught by the per-case ``except
  Exception`` and recorded as one failed question, so the run kept going
  until the hard time limit killed the worker mid-write.
"""

from __future__ import annotations

import asyncio

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from app.evaluation import (
    ChatResult,
    EvaluationCase,
    EvaluationRunner,
    RetrievalResult,
    RetrievedItem,
)
from app.evaluation.runner import EvaluationQuestionResult


def _case(index: int) -> EvaluationCase:
    return EvaluationCase(question_id=f"q{index}", question=f"question {index}")


async def _retrieve(case: EvaluationCase) -> RetrievalResult:
    return RetrievalResult(items=(RetrievedItem("d", "c", 0.5),), latency_ms=1.0)


@pytest.mark.asyncio
async def test_checkpoint_failure_cancels_in_flight_cases() -> None:
    started: list[str] = []
    cancelled: list[str] = []
    finished: list[str] = []

    async def chat(case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult:
        started.append(case.question_id)
        try:
            # q0 finishes after q1 and q2 have started; they are still running
            # when q0's checkpoint fails.
            await asyncio.sleep(0.05 if case.question_id == "q0" else 0.5)
        except asyncio.CancelledError:
            cancelled.append(case.question_id)
            raise
        finished.append(case.question_id)
        return ChatResult(answer="a", latency_ms=1.0)

    async def checkpoint(result: EvaluationQuestionResult) -> None:
        raise ConnectionError("checkpoint database unavailable")

    runner = EvaluationRunner(_retrieve, chat, concurrency=3, on_result=checkpoint)
    with pytest.raises(ConnectionError):
        await runner.run([_case(0), _case(1), _case(2)])
    # The siblings must be cancelled and awaited before run() returns, not
    # left running after the caller has marked the run as failed.
    assert sorted(started) == ["q0", "q1", "q2"]
    assert sorted(cancelled) == ["q1", "q2"]
    assert finished == ["q0"]
    await asyncio.sleep(0.6)
    assert finished == ["q0"]


@pytest.mark.asyncio
async def test_soft_time_limit_is_not_recorded_as_a_question_failure() -> None:
    calls: list[str] = []

    async def chat(case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult:
        calls.append(case.question_id)
        raise SoftTimeLimitExceeded()

    runner = EvaluationRunner(_retrieve, chat, max_attempts=3, retry_backoff_seconds=0.0)
    with pytest.raises(SoftTimeLimitExceeded):
        await runner.run([_case(0), _case(1)])
    assert calls == ["q0"]


@pytest.mark.asyncio
async def test_custom_fatal_errors_stop_the_run() -> None:
    class Abort(Exception):
        pass

    async def chat(case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult:
        raise Abort()

    runner = EvaluationRunner(_retrieve, chat, fatal_errors=(Abort,))
    with pytest.raises(Abort):
        await runner.run([_case(0)])


@pytest.mark.asyncio
async def test_ordinary_errors_still_become_failed_questions() -> None:
    async def chat(case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult:
        raise RuntimeError("provider said no")

    result = await EvaluationRunner(_retrieve, chat).run([_case(0)])
    assert result.questions[0].error == "RuntimeError:unexpected"
