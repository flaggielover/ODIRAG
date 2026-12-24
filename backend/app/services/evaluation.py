from __future__ import annotations

import asyncio
import json
import re
import shutil
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean
from typing import Any

import structlog
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from app.evaluation import (
    ChatResult,
    EvaluationCase,
    EvaluationRunner,
    EvaluationRunResult,
    RetrievalResult,
    RetrievedItem,
    write_evaluation_reports,
)
from app.evaluation.comparison import compare_reports
from app.evaluation.protocol import (
    CORPUS_VERSION_DESCRIPTION,
    CORPUS_VERSION_SCOPE,
    LEGACY_DEFAULT_TOP_K,
    PROTOCOL_DESCRIPTIONS,
    EvaluationProtocol,
    canonical_fingerprint,
    code_version,
    corpus_version_of,
    dataset_version,
    pipeline_config,
    request_filters,
)
from app.evaluation.runner import (
    FATAL_ERRORS,
    EvaluationQuestionResult,
    question_result_from_json,
    question_result_to_json,
)
from app.metrics import classify_error
from app.models import DataLineage, EvaluationQuestion, EvaluationRun
from app.repositories.evaluation import DISPATCH_INTERVAL, EvaluationRepository
from app.repositories.observability import ObservabilityRepository
from app.retrieval import RetrievalMode
from app.schemas.evaluation import (
    EvaluationMatrixRequest,
    EvaluationQuestionInput,
    EvaluationRunRequest,
)
from app.services.chat import ChatAnswer, ChatService

HALLUCINATION_METHOD = "lexical_claim_overlap_proxy_v2"
_logger = structlog.get_logger(__name__)

RUN_STATUS_QUEUED = "queued"
RUN_STATUS_RUNNING = "running"
RUN_STATUS_COMPLETED = "completed"
RUN_STATUS_FAILED = "failed"
RUN_STATUS_INTERRUPTED = "interrupted"
RESUMABLE_STATUSES = frozenset({RUN_STATUS_QUEUED, RUN_STATUS_FAILED, RUN_STATUS_INTERRUPTED})


ChatServiceFactory = Callable[[], AbstractAsyncContextManager[ChatService]]


def _renewal_can_retry(exc: Exception) -> bool:
    # asyncpg connect errors can escape directly (SQLAlchemy 2.0) or be
    # wrapped by the dialect (2.1). Classify both by the server's SQLSTATE.
    cause = exc.orig if isinstance(exc, DBAPIError) else exc
    state = getattr(cause, "sqlstate", None) or getattr(cause, "pgcode", None)
    if state:
        return state in {
            "08000",
            "08001",
            "08003",
            "08006",  # connection loss
            "25006",  # read-only transaction during failover
            "40001",
            "40P01",
            "55P03",  # transaction conflict or lock contention
            "53300",  # connection slots exhausted
            "57014",  # statement timeout / server-side query cancellation
            "57P01",
            "57P02",
            "57P03",  # shutdown or recovery
            "57P05",  # idle session timeout
        }
    return isinstance(exc, (DBAPIError, PoolTimeout, OSError))


class EvaluationConfigMismatchError(ValueError):
    """The pipeline differs from the one a run was started with."""


class EvaluationNotClaimableError(ValueError):
    """The run is owned by a live execution or has already finished."""


class EvaluationLeaseLostError(RuntimeError):
    """Another execution took over this run (or it was marked interrupted)."""


# Exceptions after which a run is resumable rather than failed: the process or
# task was stopped, the questions themselves did not fail.
_INTERRUPTING_ERRORS: tuple[type[BaseException], ...] = (
    asyncio.CancelledError,
    KeyboardInterrupt,
    SystemExit,
    *FATAL_ERRORS,
)


@dataclass(frozen=True, slots=True)
class EvaluationExecutionOptions:
    concurrency: int = 1
    case_timeout_seconds: float | None = None
    max_attempts: int = 1
    retry_backoff_seconds: float = 0.5


class EvaluationApplicationService:
    def __init__(
        self,
        repository: EvaluationRepository,
        chat_service: ChatService,
        *,
        artifact_root: Path,
        embedding_model: str,
        rerank_model: str | None,
        default_retrieval_version: str,
        default_prompt_version: str,
        chat_service_factory: ChatServiceFactory | None = None,
        stale_after_seconds: float = 900.0,
        live_bm25_index: Callable[[], object] | None = None,
    ) -> None:
        self.repository = repository
        self.chat_service = chat_service
        # The BM25 index the process serves right now (the runtime swaps the
        # object on every reindex). Without it, the chat service's own index
        # is used and a reindex during a run cannot be detected.
        self.live_bm25_index = live_bm25_index
        # Optional per-case ChatService with its own database session. Required
        # for concurrency > 1: ChatService writes traces through its session,
        # and one AsyncSession must not be used by concurrent tasks.
        self.chat_service_factory = chat_service_factory
        self.artifact_root = artifact_root.resolve()
        self.embedding_model = embedding_model
        self.rerank_model = rerank_model
        self.default_retrieval_version = default_retrieval_version
        self.default_prompt_version = default_prompt_version
        # A running run whose heartbeat is older than this may be claimed by
        # another execution (its worker is presumed dead).
        self.stale_after_seconds = stale_after_seconds

    async def run(
        self,
        request: EvaluationRunRequest,
        *,
        experiment_id: int | None = None,
        run_metadata: dict[str, object] | None = None,
        additional_filters: dict[str, Any] | None = None,
        options: EvaluationExecutionOptions | None = None,
    ) -> EvaluationRun:
        self._check_options(options)
        run = await self.create_run(
            request,
            experiment_id=experiment_id,
            run_metadata=run_metadata,
            additional_filters=additional_filters,
            status=RUN_STATUS_QUEUED,
        )
        return await self.execute(run, options=options)

    async def create_run(
        self,
        request: EvaluationRunRequest,
        *,
        experiment_id: int | None = None,
        run_metadata: dict[str, object] | None = None,
        additional_filters: dict[str, Any] | None = None,
        status: str = RUN_STATUS_QUEUED,
        dispatch_options: dict[str, Any] | None = None,
    ) -> EvaluationRun:
        """Resolve questions and persist a run with its full configuration snapshot."""

        questions = await self._resolve_questions(
            question_ids=request.question_ids,
            inline_questions=request.questions,
            category=request.category,
        )
        return await self._create_resolved(
            request,
            questions,
            experiment_id=experiment_id,
            run_metadata=run_metadata,
            additional_filters=additional_filters,
            status=status,
            dispatch_options=dispatch_options,
        )

    def deployment_config(self) -> dict[str, Any]:
        """What a production-protocol run of this process would be measured against."""

        pipeline = pipeline_config(self.chat_service)
        return {
            "pipeline": pipeline,
            "pipeline_fingerprint": canonical_fingerprint(pipeline),
            "corpus_version": corpus_version_of(self._current_bm25_index()),
            "code_version": code_version(),
        }

    def resolved_top_k(self, request: EvaluationRunRequest) -> int:
        if request.top_k is not None:
            return request.top_k
        if request.protocol is EvaluationProtocol.LEGACY_ORACLE_FILTERS:
            return LEGACY_DEFAULT_TOP_K
        return int(self.chat_service.retrieval_engine.config.final_top_k)

    async def _create_resolved(
        self,
        request: EvaluationRunRequest,
        questions: list[EvaluationQuestion],
        *,
        experiment_id: int | None,
        run_metadata: dict[str, object] | None,
        additional_filters: dict[str, Any] | None,
        status: str,
        dispatch_options: dict[str, Any] | None = None,
    ) -> EvaluationRun:
        top_k = self.resolved_top_k(request)
        pipeline = pipeline_config(self.chat_service)
        retrieval_version = self._canonical_retrieval_version(request)
        prompt_version = request.prompt_version or self.default_prompt_version
        measured = {
            "protocol": request.protocol.value,
            "retrieval_mode": request.retrieval_mode.value,
            "top_k": top_k,
            "experiment_filters": _json_object(additional_filters or {}),
            "retrieval_version": retrieval_version,
            "prompt_version": prompt_version,
            "pipeline": pipeline,
        }
        config = {
            **measured,
            "protocol_description": PROTOCOL_DESCRIPTIONS[request.protocol],
            "question_ids": [question.question_id for question in questions],
            "run_metadata": _json_object(run_metadata or {}),
            "request": request.model_dump(mode="json", exclude={"questions"}),
        }
        now = _utc_now()
        if dispatch_options is not None:
            config["dispatch_options"] = dispatch_options
        run = await self.repository.create_run(
            EvaluationRun(
                run_name=request.run_name,
                experiment_id=experiment_id,
                retrieval_version=retrieval_version,
                prompt_version=prompt_version,
                embedding_model=self.embedding_model,
                rerank_model=self.rerank_model,
                top_k=top_k,
                started_at=now if status == RUN_STATUS_RUNNING else None,
                heartbeat_at=now if status == RUN_STATUS_RUNNING else None,
                status=status,
                dispatch_after=now + DISPATCH_INTERVAL if dispatch_options is not None else None,
                protocol=request.protocol.value,
                config_json=config,
                config_fingerprint=canonical_fingerprint(measured),
                dataset_version=dataset_version(questions),
                corpus_version=corpus_version_of(self._current_bm25_index())[:96],
                code_version=code_version(),
                question_count=len(questions),
            )
        )
        await self.repository.commit()
        return run

    async def execute(
        self,
        run: EvaluationRun,
        *,
        options: EvaluationExecutionOptions | None = None,
        allow_config_change: bool = False,
        generation: int | None = None,
    ) -> EvaluationRun:
        """Run (or resume) the questions of a persisted run.

        Questions already checkpointed as ``completed`` are reused, so a run
        interrupted by a worker crash or timeout continues where it stopped.
        A resumed run must measure the same pipeline it started with.
        """

        options = self._check_options(options)
        config = dict(run.config_json or {})
        if "question_ids" not in config:
            raise ValueError("evaluation run has no configuration snapshot and cannot be executed")
        current_fingerprint = self._measured_fingerprint(config)
        if current_fingerprint != run.config_fingerprint and not allow_config_change:
            raise EvaluationConfigMismatchError(
                "the answer pipeline changed since this run started; "
                "start a new run instead of resuming"
            )
        question_ids = [str(item) for item in config["question_ids"]]
        questions = await self.repository.list_verified_questions(question_ids=question_ids)
        by_id = {question.question_id: question for question in questions}
        missing = [identifier for identifier in question_ids if identifier not in by_id]
        if missing:
            raise ValueError(f"verified evaluation questions not found: {missing}")
        ordered = [by_id[identifier] for identifier in question_ids]
        if dataset_version(ordered) != run.dataset_version:
            raise EvaluationConfigMismatchError(
                "evaluation questions changed since this run started"
            )
        protocol = EvaluationProtocol(config["protocol"])
        experiment_filters = dict(config.get("experiment_filters") or {})
        cases = [
            _case(question, protocol=protocol, experiment_filters=experiment_filters)
            for question in ordered
        ]
        cases_by_id = {case.question_id: case for case in cases}

        # Take ownership atomically. A duplicate Celery delivery, a second
        # resume or a request racing a worker loses here and changes nothing.
        token = uuid.uuid4().hex
        # Sequential cases share this session with ChatService, whose failure
        # path rolls it back (DL-04) and so expires ``run``: reading an expired
        # attribute is implicit IO (MissingGreenlet). Keep the id, and reload
        # the run before using it after a case may have rolled back.
        run_id = run.id
        claimed = await self.repository.claim_run(
            run_id,
            token=token,
            claimable_statuses=tuple(RESUMABLE_STATUSES),
            generation=generation,
            stale_before=_utc_now() - timedelta(seconds=self.stale_after_seconds),
        )
        if not claimed:
            await self.repository.refresh(run)
            raise EvaluationNotClaimableError(
                f"evaluation run {run.id} in status {run.status!r} is owned by a live "
                "execution or finished and cannot be executed"
            )
        await self.repository.refresh(run)

        # One run measures one corpus: every case, sequential or on its own
        # per-case service, searches the BM25 index served when the run
        # started, even if the runtime swaps in a new index meanwhile.
        pinned_index = self._current_bm25_index()
        _use_bm25_index(self.chat_service, pinned_index)
        evaluated_corpus = corpus_version_of(pinned_index)[:96]

        def corpus_changed() -> bool:
            live = self._current_bm25_index()
            return live is not pinned_index and corpus_version_of(live)[:96] != evaluated_corpus

        async def require_lease() -> None:
            if not await self.repository.renew_lease(run_id, token=token):
                raise EvaluationLeaseLostError(
                    f"evaluation run {run_id} is no longer owned by this execution"
                )

        async def reload_if_expired() -> None:
            if inspect(run).expired_attributes:
                await self.repository.refresh(run)

        async def invalidate_and_stop() -> None:
            # Called while holding the lease. The vector store may have changed
            # with the BM25 index at any point before this was noticed, so no
            # checkpoint of this run is attributable to one corpus any more.
            await self.repository.invalidate_completed_results(run_id)
            await self.repository.commit()
            raise EvaluationConfigMismatchError(
                "the indexed corpus changed while this run was executing; its "
                "checkpoints were invalidated, resume to measure every question "
                "on the current corpus"
            )

        # The runner serializes these two callbacks on the same lock. Only
        # the first outstanding call closes the replay window. Only the last
        # successful checkpoint can reopen it, in that same transaction.
        durable = run.dispatch_after is not None
        outstanding = 0

        async def before_case() -> None:
            nonlocal outstanding
            if not outstanding:
                await require_lease()
                run.dispatch_after = None
                await self.repository.commit()
            outstanding += 1

        async def checkpoint(result: EvaluationQuestionResult) -> None:
            nonlocal outstanding
            await require_lease()
            if corpus_changed():
                await invalidate_and_stop()
            await reload_if_expired()
            await self.repository.save_question_result(
                run,
                question_id=result.case.question_id,
                status="failed" if result.error else "completed",
                attempts=result.attempts,
                error_type=result.error,
                result_json=question_result_to_json(result),
            )
            if durable:
                outstanding -= 1
                if not outstanding and not run.failed_question_count:
                    run.dispatch_after = _utc_now() + DISPATCH_INTERVAL
            await self.repository.commit()

        adapter = _ChatEvaluationAdapter(
            self.chat_service,
            retrieval_mode=RetrievalMode(config["retrieval_mode"]),
            top_k=int(config["top_k"]),
            service_factory=self.chat_service_factory if options.concurrency > 1 else None,
            bm25_index=pinned_index,
        )
        runner = EvaluationRunner(
            adapter.retrieve,
            adapter.chat,
            concurrency=options.concurrency,
            case_timeout_seconds=options.case_timeout_seconds,
            max_attempts=options.max_attempts,
            retry_backoff_seconds=options.retry_backoff_seconds,
            on_result=checkpoint,
            before_case=before_case if durable else None,
        )
        publishing = False
        try:
            # Loaded after the claim: checkpoints written by a previous owner
            # up to the moment it lost the run are all visible here.
            completed = {
                row.question_id: question_result_from_json(
                    cases_by_id[row.question_id], row.result_json
                )
                for row in await self.repository.list_question_results(run_id)
                if row.status == "completed" and row.question_id in cases_by_id
            }
            # The config fingerprint covers the pipeline, not the indexed
            # corpus. Checkpoints measured on another corpus must not be mixed
            # with new results; a run with nothing measured yet records the
            # corpus it actually evaluates.
            if evaluated_corpus != run.corpus_version and not allow_config_change:
                if completed:
                    legacy = not str(run.corpus_version or "").startswith(
                        f"{CORPUS_VERSION_SCOPE}:"
                    )
                    raise EvaluationConfigMismatchError(
                        "the indexed corpus changed since this run's checkpoints were "
                        "written"
                        + (
                            " (or they were recorded with an older corpus version "
                            "scheme that cannot prove the corpus is the same)"
                            if legacy
                            else ""
                        )
                        + "; start a new run instead of resuming"
                    )
                # Lease check and write in one statement (P1-03-R): a worker
                # that lost the run must not rewrite the new owner's corpus.
                if not await self.repository.record_corpus_version(
                    run_id, token=token, corpus_version=evaluated_corpus
                ):
                    raise EvaluationLeaseLostError(
                        f"evaluation run {run_id} is no longer owned by this execution"
                    )
                await self.repository.commit()
                await self.repository.refresh(run)
            await require_lease()
            # Do not hold a pooled connection idle while cases run elsewhere.
            await self.repository.commit()
            result = await self._run_with_heartbeat(
                run_id,
                token,
                runner.run(
                    cases,
                    run_name=run.run_name,
                    completed=completed,
                    metadata={
                        "evaluation_run_id": run.id,
                        "retrieval_version": run.retrieval_version or "",
                        "prompt_version": run.prompt_version or "",
                        "embedding_model": run.embedding_model or "",
                        "rerank_model": run.rerank_model or "",
                        **dict(config.get("run_metadata") or {}),
                        "retrieval_mode": config["retrieval_mode"],
                        "retrieval_top_k": run.top_k,
                        "protocol": protocol.value,
                        "protocol_description": PROTOCOL_DESCRIPTIONS[protocol],
                        "config_fingerprint": run.config_fingerprint or "",
                        "dataset_version": run.dataset_version or "",
                        "corpus_version": run.corpus_version or "",
                        "corpus_version_scope": CORPUS_VERSION_DESCRIPTION,
                        "vector_store_verified": False,
                        "code_version": run.code_version or "",
                        "resumed_question_count": len(completed),
                        "execution": asdict(options),
                    },
                ),
            )
            await reload_if_expired()
            if corpus_changed():
                await require_lease()
                await invalidate_and_stop()
            # Each execution writes its own directory; only the owner of the
            # lease publishes it (result_path) in the final transaction. A
            # worker that lost the run can neither overwrite the published
            # report set nor have its own published.
            output_dir = self.artifact_root / str(run_id) / token
            artifacts = write_evaluation_reports(result, output_dir)
            await self._record_lineage(run_id, result)
            aggregate = asdict(result.aggregate)
            average_latency = mean(question.sample.latency_ms for question in result.questions)
            await require_lease()
            await self.repository.finish_run(
                run,
                aggregate=aggregate,
                average_latency_ms=average_latency,
                result_path=str(artifacts.json_path.resolve()),
            )
            run.status = RUN_STATUS_COMPLETED
            publishing = True
            await self.repository.commit()
        except BaseException as exc:
            if not publishing:
                # Never published: nobody else writes this execution's
                # directory, so removing it cannot touch a valid report. After
                # a failed commit the outcome is unknown and the files stay.
                _remove_execution_dir(self.artifact_root / str(run_id) / token)
            await self._end_execution(run_id, token, exc)
            raise
        _prune_unpublished_executions(self.artifact_root / str(run_id), keep=token)
        return run

    async def _renew_heartbeat(self, run_id: int, token: str) -> None:
        async with AsyncSession(self.repository.session.bind) as session:
            if not await EvaluationRepository(session).renew_lease(run_id, token=token):
                raise EvaluationLeaseLostError(f"evaluation run {run_id} lost its lease")
            await session.commit()

    async def _heartbeat(
        self, run_id: int, token: str, *, guard: asyncio.Timeout | None = None
    ) -> None:
        # A zero-row update is definitive. A failed connection is inconclusive.
        # Use the *start* of the last confirmed renewal, never the time of a
        # failed attempt, to bound both backoff and a hung DB checkout/commit.
        clock = asyncio.get_running_loop().time
        interval = min(60.0, self.stale_after_seconds / 3)
        deadline = guard.when() if guard is not None else None
        if deadline is None:
            deadline = clock() + self.stale_after_seconds
        delay = interval
        while True:
            try:
                # The supervisor owns the timer when both tasks are running.
                # Do not cancel a driver's cleanup twice at the same deadline.
                async with nullcontext() if guard is not None else asyncio.timeout_at(deadline):
                    await asyncio.sleep(delay)
                    started = clock()
                    if started >= deadline:
                        raise TimeoutError
                    await self._renew_heartbeat(run_id, token)
                    if clock() >= deadline:
                        raise TimeoutError
            except Exception as exc:
                if not _renewal_can_retry(exc):
                    raise
                if clock() >= deadline:
                    raise EvaluationLeaseLostError("heartbeat renewal deadline elapsed") from exc
                _logger.warning(
                    "evaluation_heartbeat_deferred", run_id=run_id, error_type=type(exc).__name__
                )
                delay = min(1.0, interval / 2)
            else:
                deadline = started + self.stale_after_seconds
                if guard is not None:
                    guard.reschedule(deadline)
                # The lease and cadence both start before the transaction.
                # A slow commit already spent part (or all) of the interval.
                # Yield even when due now, without replaying missed ticks.
                delay = max(0.0, started + interval - clock())

    async def _run_with_heartbeat(
        self,
        run_id: int,
        token: str,
        evaluation: Coroutine[Any, Any, EvaluationRunResult],
    ) -> EvaluationRunResult:
        """Stop in-flight work on lease loss. Drain both tasks before releasing ownership."""
        clock = asyncio.get_running_loop().time
        guard = asyncio.timeout_at(clock() + self.stale_after_seconds)
        work = asyncio.create_task(evaluation)
        heartbeat = asyncio.create_task(self._heartbeat(run_id, token, guard=guard))
        try:
            # Cancel work on expiry without waiting for the database driver
            # to finish cleaning up a cancelled checkout or transaction.
            try:
                async with guard:
                    done, _ = await asyncio.wait(
                        (work, heartbeat), return_when=asyncio.FIRST_COMPLETED
                    )
            except TimeoutError as exc:
                raise EvaluationLeaseLostError("heartbeat renewal deadline elapsed") from exc
            if heartbeat in done:
                heartbeat.result()
            result = work.result()
        finally:
            work.cancel()
            heartbeat.cancel()
            await asyncio.gather(work, heartbeat, return_exceptions=True)
        # Even a timely answer may have waited out the lease in cleanup.
        deadline = guard.when()
        if deadline is not None and clock() >= deadline:
            raise EvaluationLeaseLostError("heartbeat renewal deadline elapsed")
        return result

    async def resume(
        self,
        run_id: int,
        *,
        options: EvaluationExecutionOptions | None = None,
        generation: int | None = None,
    ) -> EvaluationRun:
        run = await self.repository.get_run(run_id)
        if run is None:
            raise LookupError(f"evaluation run {run_id} not found")
        # No status pre-check: a status read here can be stale by the time the
        # run is claimed (found on PostgreSQL, where a second worker read
        # "running" and failed with a generic error). The atomic claim in
        # execute() is the only decision; it also admits a "running" run whose
        # worker died (stale heartbeat).
        return await self.execute(run, options=options, generation=generation)

    async def mark_stale_runs_interrupted(self, *, stale_before: datetime) -> list[int]:
        """Runs whose worker stopped sending heartbeats become resumable."""

        return await self.repository.interrupt_stale_running_runs(
            stale_before=stale_before, error_summary="heartbeat lost; resumable"
        )

    async def config_diff(self, run: EvaluationRun) -> dict[str, Any]:
        recorded = dict(run.config_json or {}).get("pipeline")
        current = self.deployment_config()
        if not isinstance(recorded, dict):
            return {
                "comparable": False,
                "reason": "run predates configuration snapshots (legacy run)",
                "differences": [],
                "current": current,
            }
        differences = _diff(recorded, current["pipeline"])
        return {
            "comparable": not differences,
            "protocol": run.protocol,
            "differences": differences,
            "recorded_corpus_version": run.corpus_version,
            "current_corpus_version": current["corpus_version"],
            "recorded_code_version": run.code_version,
            "current_code_version": current["code_version"],
        }

    async def compare(self, baseline: EvaluationRun, candidate: EvaluationRun) -> dict[str, Any]:
        warnings: list[str] = []
        if baseline.protocol != candidate.protocol:
            raise ValueError(
                "runs use different evaluation protocols "
                f"({baseline.protocol} vs {candidate.protocol}) and are not comparable"
            )
        if baseline.dataset_version != candidate.dataset_version:
            warnings.append(
                "dataset_version differs: only questions present in both runs with the "
                "same text and Gold labels are paired"
            )
        if baseline.corpus_version != candidate.corpus_version:
            warnings.append("corpus_version differs: retrieval differences may be corpus-driven")
        if baseline.protocol in (None, EvaluationProtocol.LEGACY_ORACLE_FILTERS.value):
            warnings.append("ORACLE protocol: Gold filters were injected; not production quality")
        baseline_report = await self.report(baseline)
        candidate_report = await self.report(candidate)
        comparison = compare_reports(baseline_report, candidate_report)
        excluded = comparison["excluded_from_pairing"]
        changed = len(excluded["changed_question_ids"])
        unverifiable = len(excluded["unverifiable_question_ids"])
        if changed or unverifiable:
            warnings.append(
                f"{changed} question(s) share an id but changed text or Gold labels, and "
                f"{unverifiable} cannot be verified: excluded from paired statistics"
            )
        baseline_pipeline = dict(baseline.config_json or {}).get("pipeline")
        candidate_pipeline = dict(candidate.config_json or {}).get("pipeline")
        return {
            "baseline_run_id": baseline.id,
            "candidate_run_id": candidate.id,
            "protocol": candidate.protocol,
            "warnings": warnings,
            "config_differences": (
                _diff(baseline_pipeline, candidate_pipeline)
                if isinstance(baseline_pipeline, dict) and isinstance(candidate_pipeline, dict)
                else []
            ),
            **comparison,
        }

    def _current_bm25_index(self) -> object:
        if self.live_bm25_index is not None:
            return self.live_bm25_index()
        return getattr(self.chat_service.retrieval_engine, "bm25_index", None)

    def _check_options(
        self, options: EvaluationExecutionOptions | None
    ) -> EvaluationExecutionOptions:
        options = options or EvaluationExecutionOptions()
        if options.concurrency > 1 and self.chat_service_factory is None:
            raise ValueError("concurrency > 1 requires a per-case chat service factory")
        if options.case_timeout_seconds is not None:
            # Retain the existing explicit timeout budget as a second guard.
            backoff = sum(
                options.retry_backoff_seconds * (2**attempt)
                for attempt in range(options.max_attempts - 1)
            )
            worst_case = options.case_timeout_seconds * options.max_attempts + backoff
            if worst_case >= self.stale_after_seconds:
                raise ValueError(
                    f"case timeout x attempts ({worst_case:.0f}s) must stay below the "
                    f"stale-run window ({self.stale_after_seconds:.0f}s)"
                )
        return options

    def _measured_fingerprint(self, config: dict[str, Any]) -> str:
        measured = {
            "protocol": config.get("protocol"),
            "retrieval_mode": config.get("retrieval_mode"),
            "top_k": config.get("top_k"),
            "experiment_filters": config.get("experiment_filters") or {},
            "retrieval_version": config.get("retrieval_version"),
            "prompt_version": config.get("prompt_version"),
            "pipeline": pipeline_config(self.chat_service),
        }
        return canonical_fingerprint(measured)

    async def _end_execution(self, run_id: int, token: str, exc: BaseException) -> None:
        """Record why an execution stopped, only if it still owns the run.

        Interruptions (cancellation, worker shutdown, Celery soft time limit)
        leave the run resumable; other errors mark it failed (also resumable,
        but visibly so). A lost lease writes nothing: the new owner's state
        must not be overwritten.
        """

        # Takes the id, not the run: the caller's run may already be expired
        # (a rolled-back case or the rollback below), and loading an expired
        # attribute here would need implicit IO (MissingGreenlet). The Phase 1
        # version read ``run.id`` after the rollback, so a failure in the
        # middle of a transaction left the run "running" without a trace.
        try:
            await self.repository.rollback()
            if isinstance(exc, EvaluationLeaseLostError):
                return
            status = (
                RUN_STATUS_INTERRUPTED
                if isinstance(exc, _INTERRUPTING_ERRORS)
                else RUN_STATUS_FAILED
            )
            await self.repository.release_run(
                run_id,
                token=token,
                status=status,
                error_summary=f"{exc.__class__.__name__}:{classify_error(exc)}"[:512],
            )
        except Exception as record_exc:
            # The stale-run sweep will still mark the run interrupted.
            _logger.warning(
                "evaluation_run_end_not_recorded",
                evaluation_run_id=run_id,
                error_type=record_exc.__class__.__name__,
                error_category=classify_error(record_exc),
            )

    async def run_matrix(self, request: EvaluationMatrixRequest) -> dict[str, Any]:
        questions = await self._resolve_questions(
            question_ids=request.question_ids,
            inline_questions=request.questions,
            category=request.category,
        )
        question_ids = [question.question_id for question in questions]
        matrix_runs: list[dict[str, Any]] = []
        for mode in RetrievalMode:
            run_request = EvaluationRunRequest(
                run_name=f"{request.matrix_name}-{mode.value}",
                question_ids=question_ids,
                category=request.category,
                retrieval_mode=mode,
                retrieval_version=request.retrieval_version,
                prompt_version=request.prompt_version,
                top_k=request.top_k,
                protocol=request.protocol,
            )
            run = await self._create_resolved(
                run_request,
                questions,
                experiment_id=None,
                run_metadata={
                    "evaluation_matrix": request.matrix_name,
                    "matrix_question_ids": question_ids,
                },
                additional_filters=None,
                status=RUN_STATUS_QUEUED,
            )
            run = await self.execute(run)
            report = await self.report(run)
            aggregate = report.get("aggregate")
            if not isinstance(aggregate, dict):
                raise ValueError("evaluation matrix run does not have aggregate metrics")
            matrix_runs.append(
                {
                    "retrieval_mode": mode.value,
                    "run_id": run.id,
                    "run_name": run.run_name,
                    "top_k": run.top_k,
                    "question_ids": question_ids,
                    "aggregate": aggregate,
                    "result_path": run.result_path or "",
                }
            )
        return {
            "matrix_name": request.matrix_name,
            "top_k": matrix_runs[0]["top_k"] if matrix_runs else request.top_k,
            "question_ids": question_ids,
            "runs": matrix_runs,
            "measurement_notes": [
                "All modes executed the same resolved, verified question snapshot "
                "in the same order.",
                "citation_precision and citation_recall exclude only correct refusal cases; "
                "use citation_assessed_questions as the denominator.",
                "answer_grounding_rate and unsupported_answer_rate include their "
                "explicit assessed-question denominators.",
            ],
        }

    async def _resolve_questions(
        self,
        *,
        question_ids: list[str],
        inline_questions: list[EvaluationQuestionInput],
        category: str | None,
    ) -> list[EvaluationQuestion]:
        inline_ids = await self._save_inline_questions(inline_questions)
        selected_ids = tuple(dict.fromkeys([*question_ids, *inline_ids]))
        questions = await self.repository.list_verified_questions(
            question_ids=selected_ids,
            category=category,
        )
        if selected_ids:
            found = {question.question_id for question in questions}
            missing = [identifier for identifier in selected_ids if identifier not in found]
            if missing:
                raise ValueError(f"verified evaluation questions not found: {missing}")
        if not questions:
            raise ValueError("no verified evaluation questions matched the request")
        return questions

    def _canonical_retrieval_version(self, request: EvaluationRunRequest) -> str:
        implementation_version = request.retrieval_version or self.default_retrieval_version
        return f"{implementation_version}:{request.retrieval_mode.value}"

    async def list_runs(self, *, limit: int = 100) -> list[EvaluationRun]:
        return await self.repository.list_runs(limit=limit)

    async def get_run(self, run_id: int) -> EvaluationRun | None:
        return await self.repository.get_run(run_id)

    async def report(self, run: EvaluationRun) -> dict[str, Any]:
        if not run.result_path:
            raise ValueError("evaluation run does not have a completed report")
        report_path = _resolved_path(run.result_path)
        if not report_path.is_relative_to(self.artifact_root):
            raise ValueError("evaluation report path is outside the configured artifact root")
        payload = _load_report(report_path)
        if not isinstance(payload, dict):
            raise ValueError("evaluation report payload must be an object")
        payload["run_id"] = run.id
        payload["artifacts"] = _artifact_paths(report_path.parent)
        return payload

    async def _save_inline_questions(self, questions: list[EvaluationQuestionInput]) -> list[str]:
        if not questions:
            return []
        models = [_question_model(question) for question in questions]
        await self.repository.upsert_questions(models)
        await self.repository.commit()
        return [question.question_id for question in questions]

    async def _record_lineage(
        self,
        evaluation_run_id: int,
        result: EvaluationRunResult,
    ) -> None:
        chunk_ids = tuple(
            dict.fromkeys(
                chunk_id
                for question in result.questions
                for chunk_id in question.sample.retrieved_ids
                if chunk_id
            )
        )
        observability = ObservabilityRepository(self.repository.session)
        lineages: list[DataLineage] = []
        for chunk_id in chunk_ids:
            context = await observability.citation_lineage(chunk_id)
            if context is None:
                continue
            lineages.append(
                DataLineage(
                    lineage_id=str(uuid.uuid4()),
                    source_id=context.source.id if context.source is not None else None,
                    crawl_task_id=(
                        context.crawl_task.id if context.crawl_task is not None else None
                    ),
                    document_id=context.document.id,
                    document_version_id=(
                        context.document_version.id
                        if context.document_version is not None
                        else None
                    ),
                    attachment_id=context.chunk.attachment_id,
                    chunk_id=context.chunk.id,
                    vector_point_id=context.chunk.chunk_id,
                    evaluation_run_id=evaluation_run_id,
                )
            )
        await self.repository.add_lineages(lineages)


class _ChatEvaluationAdapter:
    def __init__(
        self,
        service: ChatService,
        *,
        retrieval_mode: RetrievalMode,
        top_k: int,
        service_factory: ChatServiceFactory | None = None,
        bm25_index: object = None,
    ) -> None:
        self.service = service
        self.retrieval_mode = retrieval_mode
        self.top_k = top_k
        self.service_factory = service_factory
        self.bm25_index = bm25_index
        self._answers: dict[str, tuple[ChatAnswer, int, float]] = {}

    @asynccontextmanager
    async def _service(self) -> AsyncIterator[ChatService]:
        if self.service_factory is None:
            yield self.service
            return
        async with self.service_factory() as service:
            # A per-case service is built from the runtime's current index;
            # the run searches the index it was started on.
            _use_bm25_index(service, self.bm25_index)
            yield service

    async def retrieve(self, case: EvaluationCase) -> RetrievalResult:
        async with self._service() as service:
            answer = await service.answer(
                case.question,
                explicit_filters=dict(case.expected_filters),
                retrieval_mode=self.retrieval_mode,
                retrieval_top_k=self.top_k,
            )
            stored_trace = await service.get_trace(answer.trace_id)
        token_count = _token_count(stored_trace.token_usage_json if stored_trace else {})
        cost = float(stored_trace.cost) if stored_trace is not None else 0.0
        self._answers[case.question_id] = (answer, token_count, cost)
        retrieval_trace = answer.retrieval_trace
        hits = retrieval_trace.final_results if retrieval_trace is not None else ()
        return RetrievalResult(
            items=tuple(
                RetrievedItem(
                    document_id=hit.document_id,
                    chunk_id=hit.chunk_id,
                    score=hit.score,
                    metadata=hit.metadata,
                )
                for hit in hits
            ),
            latency_ms=(
                float(stored_trace.latency_ms)
                if stored_trace is not None
                else (
                    retrieval_trace.timings_ms.get("total", 0.0)
                    if retrieval_trace is not None
                    else 0.0
                )
            ),
            trace={
                "trace_id": answer.trace_id,
                "query_type": answer.query_type.value,
                "retrieval_mode": self.retrieval_mode.value,
                "requested_top_k": self.top_k,
                "executed_retrieval_mode": (
                    retrieval_trace.mode.value if retrieval_trace is not None else None
                ),
                "executed_top_k": (
                    retrieval_trace.config.final_top_k if retrieval_trace is not None else None
                ),
                "filters": answer.filters,
                "warnings": (list(retrieval_trace.warnings) if retrieval_trace is not None else []),
                "timings_ms": (retrieval_trace.timings_ms if retrieval_trace is not None else {}),
                # Ranked list of every executed stage with its configured depth,
                # so metric spec 2 measures Recall@K on a list that was not cut
                # below K (docs/v2/METRIC_SPECIFICATION.md).
                "stages": _stage_lists(retrieval_trace) if retrieval_trace is not None else {},
            },
        )

    async def chat(self, case: EvaluationCase, retrieval: RetrievalResult) -> ChatResult:
        answer, token_count, cost = self._answers.pop(case.question_id)
        covered = frozenset(
            point
            for point in case.expected_answer_points
            if _contains_normalized(answer.answer, point)
        )
        claim_count, hallucinated_claims = _citation_claims(answer, retrieval)
        return ChatResult(
            answer=answer.answer,
            cited_chunk_ids=frozenset(citation.chunk_id for citation in answer.citations),
            cited_document_ids=frozenset(citation.document_id for citation in answer.citations),
            covered_answer_points=covered,
            refused=answer.refusal,
            claim_count=claim_count,
            hallucinated_claims=hallucinated_claims,
            latency_ms=0.0,
            token_count=token_count,
            cost=cost,
            metadata={
                "trace_id": answer.trace_id,
                "outcome": answer.outcome,
                "failure_stage": answer.failure_stage,
                "failure_category": answer.failure_category,
                "refusal_reasons": list(answer.refusal_reasons),
                "conflicts": list(answer.conflicts),
                "outdated": list(answer.outdated),
                "hallucination_method": HALLUCINATION_METHOD,
                "selected_context_chunk_ids": list(answer.selected_context_chunk_ids),
                "generated_answer": answer.generated_answer,
                "generated_cited_chunk_ids": list(answer.generated_cited_chunk_ids),
                "answer_support_validated": answer.answer_support_validated,
                "answer_validation_decision": (
                    answer.answer_validation_decision.as_dict()
                    if answer.answer_validation_decision is not None
                    else None
                ),
            },
            # The evaluation metric deliberately does not consume the ChatService
            # gate result; it independently checks citation-bound claims below.
            grounding_validated=None,
        )


def _stage_lists(trace: Any) -> dict[str, dict[str, Any]]:
    """Each executed stage's ranked ids with the depth it was cut at.

    ``trace.config`` holds the effective per-request limits. The fused list
    is cut too: in hybrid modes RetrievalEngine keeps max(rerank_top_k,
    final_top_k) fused candidates; in single-retriever modes it is that
    retriever's list.
    """

    config = trace.config
    mode = getattr(trace.mode, "value", str(trace.mode))
    if mode == RetrievalMode.BM25.value:
        fusion_depth = config.bm25_top_k
    elif mode == RetrievalMode.VECTOR.value:
        fusion_depth = config.vector_top_k
    else:
        fusion_depth = max(config.rerank_top_k, config.final_top_k)
    stages: dict[str, tuple[Any, int | None]] = {
        "bm25": (trace.bm25_results, config.bm25_top_k),
        "vector": (trace.vector_results, config.vector_top_k),
        "fusion": (trace.fusion_results, fusion_depth),
        "rerank": (trace.rerank_results, config.rerank_top_k),
        "final": (trace.final_results, config.final_top_k),
    }
    result: dict[str, dict[str, Any]] = {}
    for name, (hits, depth_limit) in stages.items():
        if not hits and name != "final":
            continue  # stage not executed in this retrieval mode
        result[name] = {
            "chunk_ids": [hit.chunk_id for hit in hits],
            "document_ids": list(dict.fromkeys(hit.document_id for hit in hits)),
            "depth_limit": depth_limit,
        }
    return result


def _case(
    question: EvaluationQuestion,
    *,
    protocol: EvaluationProtocol,
    experiment_filters: dict[str, Any],
) -> EvaluationCase:
    return EvaluationCase(
        question_id=question.question_id,
        question=question.question,
        expected_document_ids=frozenset(question.expected_document_ids),
        expected_chunk_ids=frozenset(question.expected_chunk_ids),
        expected_answer_points=frozenset(question.expected_answer_points),
        # Only the legacy oracle protocol lets Gold filters reach retrieval.
        expected_filters=request_filters(
            protocol,
            gold_filters=question.expected_filters,
            experiment_filters=experiment_filters,
        ),
        should_refuse=question.should_refuse,
        difficulty=question.difficulty,
        category=question.category,
        metadata={"query_type": question.query_type, "protocol": protocol.value},
        # Recorded in the report as a label only; never passed to retrieval here.
        gold_filters=dict(question.expected_filters or {}),
    )


def _question_model(question: EvaluationQuestionInput) -> EvaluationQuestion:
    return EvaluationQuestion(
        question_id=question.question_id,
        question=question.question,
        query_type=question.query_type,
        expected_document_ids=question.expected_document_ids,
        expected_chunk_ids=question.expected_chunk_ids,
        expected_answer_points=question.expected_answer_points,
        expected_filters=question.expected_filters,
        should_refuse=question.should_refuse,
        difficulty=question.difficulty,
        category=question.category,
        created_by=question.created_by,
        verified=question.verified,
    )


def _citation_claims(answer: ChatAnswer, retrieval: RetrievalResult) -> tuple[int, int]:
    """Lexical claim-overlap proxy against the cited chunks.

    Phase 1 removed the former ``citation_unbound`` check: citation quotes are
    built by GroundingService as a prefix of the cited chunk itself, so the
    "quote appears in the chunk" test could never fail.
    """

    if answer.refusal or not answer.citations:
        return 0, 0
    content_by_chunk = {
        item.chunk_id: str(item.metadata.get("content", "")) for item in retrieval.items
    }
    if answer.retrieval_trace is not None:
        content_by_chunk.update(
            {hit.chunk_id: hit.content for hit in answer.retrieval_trace.final_results}
        )
    cited_text = "\n".join(
        content_by_chunk.get(citation.chunk_id, "") for citation in answer.citations
    )
    claims = _evaluation_claims(answer.answer)
    if not claims:
        return 0, 0
    hallucinated = sum(not _independent_claim_supported(claim, cited_text) for claim in claims)
    return len(claims), hallucinated


def _evaluation_claims(answer: str) -> tuple[str, ...]:
    return tuple(
        cleaned
        for part in re.split(r"[。！？!?；;\n]+", answer)
        if (cleaned := re.sub(r"https?://\S+|[（(]来源[:：].*?[)）]", " ", part).strip())
    )


def _independent_claim_supported(claim: str, evidence: str) -> bool:
    normalized_evidence = _normalize(evidence)
    exact_values = tuple(re.findall(r"(?:19|20)\d{2}|\d+(?:\.\d+)?(?:%|％|万元|亿元|元)", claim))
    if any(_normalize(value) not in normalized_evidence for value in exact_values):
        return False
    terms: set[str] = {token.lower() for token in re.findall(r"[A-Za-z][A-Za-z0-9._+-]{2,}", claim)}
    for segment in re.findall(r"[\u4e00-\u9fff]+", claim):
        terms.update(segment[index : index + 2] for index in range(max(0, len(segment) - 1)))
    terms -= {"根据", "来源", "文件", "通知", "政策", "回答", "证据"}
    if not terms:
        return True
    matched = sum(term in normalized_evidence for term in terms)
    return matched >= 2 and matched / len(terms) >= 0.2


def _contains_normalized(text: str, expected: str) -> bool:
    normalized_text = _normalize(text)
    normalized_expected = _normalize(expected)
    return bool(normalized_expected) and normalized_expected in normalized_text


def _normalize(value: str) -> str:
    return "".join(re.findall(r"[a-z0-9\u4e00-\u9fff]+", value.lower()))


def _token_count(payload: dict[str, Any]) -> int:
    for key in ("total_tokens", "tokens", "token_count"):
        value = payload.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return max(0, value)
    prompt = payload.get("prompt_tokens")
    completion = payload.get("completion_tokens")
    return sum(
        value
        for value in (prompt, completion)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
    )


_EXECUTION_DIR = re.compile(r"[0-9a-f]{32}")


def _use_bm25_index(service: ChatService, index: object) -> None:
    engine = getattr(service, "retrieval_engine", None)
    if index is not None and engine is not None and hasattr(engine, "bm25_index"):
        engine.bm25_index = index


def _remove_execution_dir(directory: Path) -> None:
    try:
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass
    except OSError as exc:
        _logger.warning(
            "evaluation_report_cleanup_failed",
            directory=directory.name,
            error_type=exc.__class__.__name__,
        )


def _prune_unpublished_executions(run_root: Path, *, keep: str) -> None:
    """Remove report directories of earlier executions of a completed run.

    Called only after this execution committed the run as completed, a final
    status no execution can claim again: every other execution directory
    belongs to an execution that lost the run or crashed, and was never
    published. Only directories named like an execution token are touched;
    files of the old single-directory layout and anything else stay.
    """

    try:
        candidates = [
            child
            for child in run_root.iterdir()
            if child.name != keep and child.is_dir() and _EXECUTION_DIR.fullmatch(child.name)
        ]
    except OSError:
        return
    for child in candidates:
        _remove_execution_dir(child)


def _artifact_paths(output_dir: Path) -> dict[str, str]:
    names = {
        "json": "evaluation.json",
        "csv": "questions.csv",
        "markdown": "report.md",
        "chart_data": "chart_data.json",
    }
    return {
        key: str((output_dir / filename).resolve())
        for key, filename in names.items()
        if (output_dir / filename).is_file()
    }


def _resolved_path(path: str) -> Path:
    return Path(path).resolve()


def _load_report(report_path: Path) -> Any:
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"evaluation report is unavailable: {exc}") from exc
    return payload


def _json_object(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))


def _diff(recorded: Any, current: Any, path: str = "") -> list[dict[str, Any]]:
    if isinstance(recorded, dict) and isinstance(current, dict):
        differences: list[dict[str, Any]] = []
        for key in sorted(set(recorded) | set(current)):
            child = f"{path}.{key}" if path else str(key)
            differences.extend(_diff(recorded.get(key), current.get(key), child))
        return differences
    if recorded != current:
        return [{"path": path, "recorded": recorded, "current": current}]
    return []


def _utc_now() -> datetime:
    return datetime.now(UTC)
