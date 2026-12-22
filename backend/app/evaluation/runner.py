from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from app.evaluation.metrics import (
    EvaluationAggregate,
    EvaluationSample,
    EvaluationSampleMetrics,
    evaluate_sample,
    evaluate_samples,
)
from app.metrics import classify_error
from app.providers import ProviderUnavailableError


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    question_id: str
    question: str
    expected_document_ids: frozenset[str] = frozenset()
    expected_chunk_ids: frozenset[str] = frozenset()
    expected_answer_points: frozenset[str] = frozenset()
    expected_citation_ids: frozenset[str] = frozenset()
    # Filters passed into retrieval for this case (legacy name): under the
    # production protocol the experiment filters, under legacy_oracle_filters
    # Gold filters merged with them. A runtime setting, not a label.
    expected_filters: Mapping[str, object] = field(default_factory=dict)
    should_refuse: bool = False
    difficulty: str | None = None
    category: str | None = None
    metadata: Mapping[str, object] = field(default_factory=dict)
    # The item's Gold filter labels, whatever reached retrieval; None when the
    # caller does not know them (the report then cannot prove item identity).
    gold_filters: Mapping[str, object] | None = None


@dataclass(frozen=True, slots=True)
class RetrievedItem:
    document_id: str
    chunk_id: str
    score: float = 0.0
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    items: tuple[RetrievedItem, ...] = ()
    latency_ms: float | None = None
    token_count: int = 0
    cost: float = 0.0
    trace: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ChatResult:
    answer: str
    cited_chunk_ids: frozenset[str] = frozenset()
    cited_document_ids: frozenset[str] = frozenset()
    covered_answer_points: frozenset[str] = frozenset()
    refused: bool = False
    claim_count: int = 0
    hallucinated_claims: int = 0
    latency_ms: float | None = None
    token_count: int = 0
    cost: float = 0.0
    metadata: Mapping[str, object] = field(default_factory=dict)
    grounding_validated: bool | None = None


class RetrievalCallback(Protocol):
    async def __call__(self, case: EvaluationCase) -> RetrievalResult: ...


class ChatCallback(Protocol):
    async def __call__(self, case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult: ...


@dataclass(frozen=True, slots=True)
class EvaluationQuestionResult:
    case: EvaluationCase
    sample: EvaluationSample
    metrics: EvaluationSampleMetrics
    retrieval: RetrievalResult | None
    chat: ChatResult | None
    error_stage: str | None = None
    error: str | None = None
    attempts: int = 1


ResultCallback = Callable[[EvaluationQuestionResult], Awaitable[None]]
# Transient failures worth retrying. Anything else (bad data, programming
# errors) fails the question immediately so it is visible, not masked.
RETRYABLE_ERRORS: tuple[type[BaseException], ...] = (TimeoutError, ConnectionError, OSError)
# HTTP statuses a remote provider returns for transient conditions.
TRANSIENT_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def is_retryable(exc: BaseException, retryable: tuple[type[BaseException], ...]) -> bool:
    """Whether one failed attempt is worth repeating.

    Remote embedding/LLM/rerank providers wrap network failures, timeouts and
    HTTP errors in ``ProviderUnavailableError`` (a ``RuntimeError``), so the
    exception type alone never matched ``RETRYABLE_ERRORS``. The wrapped cause
    decides: transport errors and transient HTTP statuses are retried;
    configuration errors (no cause, e.g. a missing API key) and other HTTP
    errors are not.
    """

    if isinstance(exc, retryable):
        return True
    if not isinstance(exc, ProviderUnavailableError):
        return False
    cause = exc.__cause__
    if isinstance(cause, httpx.HTTPStatusError):
        return cause.response.status_code in TRANSIENT_HTTP_STATUSES
    return isinstance(cause, (httpx.TransportError, *retryable))


def _default_fatal_errors() -> tuple[type[BaseException], ...]:
    """Exceptions that must stop the whole run instead of failing one question.

    Celery raises ``SoftTimeLimitExceeded`` (an ``Exception`` subclass) inside
    whatever code is running when the task's soft limit expires. Recording it
    as one failed question would let the run continue until the hard limit
    kills the worker in the middle of a database write.
    """

    try:
        from celery.exceptions import SoftTimeLimitExceeded
    except ImportError:  # pragma: no cover - celery is a runtime dependency
        return ()
    return (SoftTimeLimitExceeded,)


FATAL_ERRORS: tuple[type[BaseException], ...] = _default_fatal_errors()


@dataclass(frozen=True, slots=True)
class EvaluationRunResult:
    run_name: str
    started_at: datetime
    finished_at: datetime
    aggregate: EvaluationAggregate
    questions: tuple[EvaluationQuestionResult, ...]
    metadata: Mapping[str, object] = field(default_factory=dict)


class EvaluationRunner:
    """Execute verified cases through injected retrieval and chat implementations.

    ``concurrency`` > 1 requires callbacks that are safe to run concurrently
    (e.g. each case uses its own database session). ``case_timeout_seconds``
    bounds one attempt of retrieval + chat; ``max_attempts`` retries
    transient failures with exponential backoff. ``on_result`` is awaited
    once per finished case (checkpointing); ``completed`` holds results of a
    previous interrupted run that are reused instead of re-executed.
    """

    def __init__(
        self,
        retrieval_callback: RetrievalCallback,
        chat_callback: ChatCallback,
        *,
        fail_fast: bool = False,
        clock: Callable[[], float] = time.perf_counter,
        concurrency: int = 1,
        case_timeout_seconds: float | None = None,
        max_attempts: int = 1,
        retry_backoff_seconds: float = 0.5,
        retryable: tuple[type[BaseException], ...] = RETRYABLE_ERRORS,
        on_result: ResultCallback | None = None,
        before_case: Callable[[], Awaitable[None]] | None = None,
        fatal_errors: tuple[type[BaseException], ...] = FATAL_ERRORS,
    ) -> None:
        if concurrency < 1:
            raise ValueError("concurrency must be >= 1")
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self.retrieval_callback = retrieval_callback
        self.chat_callback = chat_callback
        self.fail_fast = fail_fast
        self.clock = clock
        self.concurrency = concurrency
        self.case_timeout_seconds = case_timeout_seconds
        self.max_attempts = max_attempts
        self.retry_backoff_seconds = retry_backoff_seconds
        self.retryable = retryable
        self.on_result = on_result
        self.before_case = before_case
        self.fatal_errors = fatal_errors

    async def run(
        self,
        cases: Sequence[EvaluationCase],
        *,
        run_name: str = "evaluation",
        metadata: Mapping[str, object] | None = None,
        completed: Mapping[str, EvaluationQuestionResult] | None = None,
    ) -> EvaluationRunResult:
        started_at = datetime.now(UTC)
        previous = dict(completed or {})
        semaphore = asyncio.Semaphore(self.concurrency)
        callback_lock = asyncio.Lock()
        stopping = asyncio.Event()

        async def execute(case: EvaluationCase) -> EvaluationQuestionResult:
            if case.question_id in previous:
                return previous[case.question_id]
            # The checkpoint is part of the case: holding the slot until it is
            # written makes concurrency=1 strictly sequential, so callers may
            # share one database session between the pipeline and checkpoints.
            async with semaphore:
                # A case waiting for a slot must not start once another case
                # has failed the run (the release that wakes it can run before
                # the failure reaches the caller).
                if stopping.is_set():
                    raise asyncio.CancelledError()
                try:
                    if self.before_case is not None:
                        async with callback_lock:
                            if stopping.is_set():
                                raise asyncio.CancelledError()
                            await self.before_case()
                    result = await self._run_case(case)
                    if self.on_result is not None:
                        async with callback_lock:
                            await self.on_result(result)
                except BaseException:
                    stopping.set()
                    raise
            return result

        # Results are collected in input order, so reports stay deterministic.
        # Unlike a bare gather, a failure in one case (a checkpoint that cannot
        # be written, a fatal error, cancellation of the run) cancels and awaits
        # the other in-flight cases before propagating: nothing keeps calling
        # the pipeline or writing checkpoints after the caller saw the error.
        tasks = [asyncio.ensure_future(execute(case)) for case in cases]
        try:
            results = list(await asyncio.gather(*tasks))
        except BaseException:
            # Cancelling gather already cancels its children. A second
            # cancellation can interrupt a sibling's rollback/driver close
            # while SQLAlchemy is still finalizing an active statement.
            for task in tasks:
                if not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finished_at = datetime.now(UTC)
        samples = [result.sample for result in results]
        return EvaluationRunResult(
            run_name=run_name,
            started_at=started_at,
            finished_at=finished_at,
            aggregate=evaluate_samples(samples),
            questions=tuple(results),
            metadata=dict(metadata or {}),
        )

    async def _run_case(self, case: EvaluationCase) -> EvaluationQuestionResult:
        attempt = 0
        while True:
            attempt += 1
            result, exc = await self._attempt(case)
            if exc is None:
                return _with_attempts(result, attempt)
            if self.fail_fast:
                raise exc
            if attempt >= self.max_attempts or not is_retryable(exc, self.retryable):
                return _with_attempts(result, attempt)
            await asyncio.sleep(self.retry_backoff_seconds * (2 ** (attempt - 1)))

    async def _attempt(
        self, case: EvaluationCase
    ) -> tuple[EvaluationQuestionResult, BaseException | None]:
        retrieval: RetrievalResult | None = None
        chat: ChatResult | None = None
        retrieval_latency = 0.0
        chat_latency = 0.0
        error_stage: str | None = None
        error: str | None = None
        failure: BaseException | None = None
        started = self.clock()

        async def both() -> None:
            nonlocal retrieval, chat, retrieval_latency, chat_latency, started
            started = self.clock()
            retrieval = await self.retrieval_callback(case)
            retrieval_latency = self._latency(retrieval.latency_ms, started)
            started = self.clock()
            chat = await self.chat_callback(case, retrieval)
            chat_latency = self._latency(chat.latency_ms, started)

        try:
            if self.case_timeout_seconds is None:
                await both()
            else:
                await asyncio.wait_for(both(), timeout=self.case_timeout_seconds)
        except Exception as exc:
            if self.fatal_errors and isinstance(exc, self.fatal_errors):
                raise
            failure = exc
            if retrieval is None:
                retrieval_latency = self._latency(None, started)
                error_stage = "retrieval"
            else:
                chat_latency = self._latency(None, started)
                error_stage = "chat"
            # Exception messages can echo provider URLs or credentials; only
            # the type and a coarse category are written to reports.
            error = f"{exc.__class__.__name__}:{classify_error(exc)}"
        sample = self._sample(
            case,
            retrieval,
            chat,
            latency_ms=retrieval_latency + chat_latency,
            evaluation_failed=error is not None,
        )
        result = EvaluationQuestionResult(
            case=case,
            sample=sample,
            metrics=evaluate_sample(sample),
            retrieval=retrieval,
            chat=chat,
            error_stage=error_stage,
            error=error,
        )
        return result, failure

    def _latency(self, explicit_ms: float | None, started: float) -> float:
        if explicit_ms is not None:
            return max(0.0, explicit_ms)
        return max(0.0, (self.clock() - started) * 1000)

    @staticmethod
    def _sample(
        case: EvaluationCase,
        retrieval: RetrievalResult | None,
        chat: ChatResult | None,
        *,
        latency_ms: float,
        evaluation_failed: bool = False,
    ) -> EvaluationSample:
        items = retrieval.items if retrieval is not None else ()
        retrieved_chunks = tuple(item.chunk_id for item in items if item.chunk_id)
        retrieved_documents = tuple(
            dict.fromkeys(item.document_id for item in items if item.document_id)
        )
        expected_citations = case.expected_citation_ids or case.expected_chunk_ids
        return EvaluationSample(
            retrieved_ids=retrieved_chunks,
            relevant_ids=case.expected_chunk_ids,
            expected_answer_points=case.expected_answer_points,
            covered_answer_points=(chat.covered_answer_points if chat is not None else frozenset()),
            expected_citation_ids=expected_citations,
            cited_ids=chat.cited_chunk_ids if chat is not None else frozenset(),
            should_refuse=case.should_refuse,
            refused=chat.refused if chat is not None else False,
            hallucinated_claims=chat.hallucinated_claims if chat is not None else 0,
            claim_count=chat.claim_count if chat is not None else 0,
            latency_ms=latency_ms,
            token_count=(retrieval.token_count if retrieval is not None else 0)
            + (chat.token_count if chat is not None else 0),
            cost=(retrieval.cost if retrieval is not None else 0.0)
            + (chat.cost if chat is not None else 0.0),
            retrieved_document_ids=retrieved_documents,
            relevant_document_ids=case.expected_document_ids,
            cited_document_ids=(chat.cited_document_ids if chat is not None else frozenset()),
            grounding_validated=(chat.grounding_validated if chat is not None else None),
            evaluation_failed=evaluation_failed,
        )


def _with_attempts(result: EvaluationQuestionResult, attempts: int) -> EvaluationQuestionResult:
    return EvaluationQuestionResult(
        case=result.case,
        sample=result.sample,
        metrics=result.metrics,
        retrieval=result.retrieval,
        chat=result.chat,
        error_stage=result.error_stage,
        error=result.error,
        attempts=attempts,
    )


_SAMPLE_SET_FIELDS = frozenset(
    {
        "relevant_ids",
        "expected_answer_points",
        "covered_answer_points",
        "expected_citation_ids",
        "cited_ids",
        "relevant_document_ids",
        "cited_document_ids",
    }
)
_SAMPLE_TUPLE_FIELDS = frozenset({"retrieved_ids", "retrieved_document_ids"})


def question_result_to_json(result: EvaluationQuestionResult) -> dict[str, Any]:
    """Checkpoint payload sufficient to rebuild the result for reports."""

    sample = asdict(result.sample)
    for key, value in sample.items():
        if isinstance(value, frozenset):
            sample[key] = sorted(value)
        elif isinstance(value, tuple):
            sample[key] = list(value)
    retrieval = result.retrieval
    chat = result.chat
    return {
        "question_id": result.case.question_id,
        "sample": sample,
        "retrieval": (
            {
                "items": [
                    {
                        "document_id": item.document_id,
                        "chunk_id": item.chunk_id,
                        "score": item.score,
                    }
                    for item in retrieval.items
                ],
                "latency_ms": retrieval.latency_ms,
                "token_count": retrieval.token_count,
                "cost": retrieval.cost,
                "trace": _plain(retrieval.trace),
            }
            if retrieval is not None
            else None
        ),
        "chat": (
            {
                "answer": chat.answer,
                "cited_chunk_ids": sorted(chat.cited_chunk_ids),
                "cited_document_ids": sorted(chat.cited_document_ids),
                "covered_answer_points": sorted(chat.covered_answer_points),
                "refused": chat.refused,
                "claim_count": chat.claim_count,
                "hallucinated_claims": chat.hallucinated_claims,
                "latency_ms": chat.latency_ms,
                "token_count": chat.token_count,
                "cost": chat.cost,
                "metadata": _plain(chat.metadata),
                "grounding_validated": chat.grounding_validated,
            }
            if chat is not None
            else None
        ),
        "error_stage": result.error_stage,
        "error": result.error,
        "attempts": result.attempts,
    }


def question_result_from_json(
    case: EvaluationCase, payload: Mapping[str, Any]
) -> EvaluationQuestionResult:
    raw: dict[str, Any] = dict(payload["sample"])
    kwargs: dict[str, Any] = {}
    for key, value in raw.items():
        if key in _SAMPLE_SET_FIELDS:
            kwargs[key] = frozenset(value)
        elif key in _SAMPLE_TUPLE_FIELDS:
            kwargs[key] = tuple(value)
        else:
            kwargs[key] = value
    sample = EvaluationSample(**kwargs)
    retrieval_payload = payload.get("retrieval")
    retrieval = (
        RetrievalResult(
            items=tuple(
                RetrievedItem(
                    item["document_id"],
                    item["chunk_id"],
                    float(item["score"]),
                    dict(item.get("metadata") or {}),
                )
                for item in retrieval_payload["items"]
            ),
            latency_ms=retrieval_payload["latency_ms"],
            token_count=int(retrieval_payload["token_count"]),
            cost=float(retrieval_payload["cost"]),
            trace=dict(retrieval_payload["trace"]),
        )
        if retrieval_payload is not None
        else None
    )
    chat_payload = payload.get("chat")
    chat = (
        ChatResult(
            answer=chat_payload["answer"],
            cited_chunk_ids=frozenset(chat_payload["cited_chunk_ids"]),
            cited_document_ids=frozenset(chat_payload["cited_document_ids"]),
            covered_answer_points=frozenset(chat_payload["covered_answer_points"]),
            refused=bool(chat_payload["refused"]),
            claim_count=int(chat_payload["claim_count"]),
            hallucinated_claims=int(chat_payload["hallucinated_claims"]),
            latency_ms=chat_payload["latency_ms"],
            token_count=int(chat_payload["token_count"]),
            cost=float(chat_payload["cost"]),
            metadata=dict(chat_payload["metadata"]),
            grounding_validated=chat_payload["grounding_validated"],
        )
        if chat_payload is not None
        else None
    )
    return EvaluationQuestionResult(
        case=case,
        sample=sample,
        metrics=evaluate_sample(sample),
        retrieval=retrieval,
        chat=chat,
        error_stage=payload.get("error_stage"),
        error=payload.get("error"),
        attempts=int(payload.get("attempts", 1)),
    )


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_plain(item) for item in value]
        return sorted(items, key=str) if isinstance(value, (set, frozenset)) else items
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)
