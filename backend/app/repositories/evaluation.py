from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    DataLineage,
    EvaluationQuestion,
    EvaluationQuestionResult,
    EvaluationRun,
    Experiment,
)

DISPATCH_INTERVAL = timedelta(seconds=60)


class EvaluationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def upsert_questions(
        self, questions: Sequence[EvaluationQuestion]
    ) -> list[EvaluationQuestion]:
        if not questions:
            return []
        identifiers = [question.question_id for question in questions]
        result = await self.session.execute(
            select(EvaluationQuestion).where(EvaluationQuestion.question_id.in_(identifiers))
        )
        existing = {question.question_id: question for question in result.scalars()}
        saved: list[EvaluationQuestion] = []
        for incoming in questions:
            current = existing.get(incoming.question_id)
            if current is None:
                self.session.add(incoming)
                saved.append(incoming)
                continue
            for field in _QUESTION_FIELDS:
                setattr(current, field, getattr(incoming, field))
            saved.append(current)
        await self.session.flush()
        return saved

    async def list_verified_questions(
        self,
        *,
        question_ids: Sequence[str] = (),
        category: str | None = None,
    ) -> list[EvaluationQuestion]:
        statement = select(EvaluationQuestion).where(EvaluationQuestion.verified.is_(True))
        if question_ids:
            statement = statement.where(EvaluationQuestion.question_id.in_(question_ids))
        if category is not None:
            statement = statement.where(EvaluationQuestion.category == category)
        statement = statement.order_by(EvaluationQuestion.question_id)
        result = await self.session.execute(statement)
        return list(result.scalars())

    async def create_run(self, run: EvaluationRun) -> EvaluationRun:
        self.session.add(run)
        await self.session.flush()
        return run

    async def add_lineages(self, lineages: Sequence[DataLineage]) -> None:
        if not lineages:
            return
        self.session.add_all(lineages)
        await self.session.flush()

    async def finish_run(
        self,
        run: EvaluationRun,
        *,
        aggregate: dict[str, float | int],
        average_latency_ms: float,
        result_path: str,
    ) -> EvaluationRun:
        await self.refresh_progress(run)
        if (
            run.completed_question_count + run.failed_question_count != aggregate["question_count"]
            or run.failed_question_count != aggregate["evaluation_error_count"]
        ):
            raise RuntimeError("checkpoint count does not match evaluation report")
        run.dispatch_after = None
        run.finished_at = datetime.now(UTC)
        run.question_count = int(aggregate["question_count"])
        run.recall_at_1 = _decimal(aggregate["recall_at_1"])
        run.recall_at_5 = _decimal(aggregate["recall_at_5"])
        run.recall_at_10 = _decimal(aggregate["recall_at_10"])
        run.mrr = _decimal(aggregate["mrr"])
        run.ndcg = _decimal(aggregate["ndcg_at_10"])
        run.citation_accuracy = _decimal(aggregate["citation_accuracy"])
        run.refusal_accuracy = _decimal(aggregate["refusal_accuracy"])
        run.hallucination_rate = _decimal(aggregate["hallucination_rate"])
        run.average_latency = _decimal(average_latency_ms)
        run.p95_latency = _decimal(aggregate["p95_latency_ms"])
        run.average_cost = _decimal(aggregate["average_cost"])
        run.result_path = result_path
        await self.session.flush()
        return run

    async def list_runs(self, *, limit: int = 100) -> list[EvaluationRun]:
        result = await self.session.execute(
            select(EvaluationRun).order_by(EvaluationRun.created_at.desc()).limit(limit)
        )
        return list(result.scalars())

    async def get_run(self, run_id: int) -> EvaluationRun | None:
        return await self.session.get(EvaluationRun, run_id)

    async def list_question_results(self, run_id: int) -> list[EvaluationQuestionResult]:
        result = await self.session.execute(
            select(EvaluationQuestionResult)
            .where(EvaluationQuestionResult.evaluation_run_id == run_id)
            .order_by(EvaluationQuestionResult.id)
        )
        return list(result.scalars())

    async def save_question_result(
        self,
        run: EvaluationRun,
        *,
        question_id: str,
        status: str,
        attempts: int,
        error_type: str | None,
        result_json: dict[str, Any],
    ) -> EvaluationQuestionResult:
        """Upsert one question checkpoint and advance the run's progress counters."""

        existing = await self.session.execute(
            select(EvaluationQuestionResult).where(
                EvaluationQuestionResult.evaluation_run_id == run.id,
                EvaluationQuestionResult.question_id == question_id,
            )
        )
        row = existing.scalar_one_or_none()
        if row is None:
            row = EvaluationQuestionResult(
                evaluation_run_id=run.id,
                question_id=question_id,
                status=status,
                attempts=0,
                result_json={},
            )
            self.session.add(row)
        row.status = status
        row.attempts = (row.attempts or 0) + attempts
        row.error_type = error_type[:128] if error_type else None
        row.result_json = result_json
        await self.session.flush()
        await self.refresh_progress(run)
        return row

    async def refresh_progress(self, run: EvaluationRun) -> None:
        """Caller holds the owner row lock from renew_lease until commit.

        Only the durable unique checkpoints count, including on resume. Refresh
        first so ORM dirty checking cannot suppress a correction to a stale row.
        """
        await self.session.refresh(run, ["completed_question_count", "failed_question_count"])
        counts = await self.session.execute(
            select(EvaluationQuestionResult.status, func.count())
            .where(EvaluationQuestionResult.evaluation_run_id == run.id)
            .group_by(EvaluationQuestionResult.status)
        )
        by_status = {str(name): int(count) for name, count in counts.all()}
        run.completed_question_count = by_status.get("completed", 0)
        run.failed_question_count = by_status.get("failed", 0)
        run.heartbeat_at = datetime.now(UTC)
        await self.session.flush()

    async def claim_run(
        self,
        run_id: int,
        *,
        token: str,
        claimable_statuses: Sequence[str],
        stale_before: datetime,
        generation: int | None = None,
    ) -> bool:
        """Atomically take ownership of a run (compare-and-set).

        A run is claimable when it is in one of ``claimable_statuses`` or is
        ``running`` with a heartbeat older than ``stale_before`` (its worker
        died before the stale-run sweep marked it). Exactly one of several
        concurrent claimers succeeds; the winner's token guards every later
        write of that execution.
        """

        now = datetime.now(UTC)
        # A delayed broker message must never start a failed run or supersede
        # newer resume options. Direct callers still use the regular resume API.
        guards = (
            ()
            if generation is None
            else (
                EvaluationRun.dispatch_generation == generation,
                EvaluationRun.status != "failed",
                or_(EvaluationRun.status == "queued", EvaluationRun.dispatch_after.is_not(None)),
            )
        )
        result = await self.session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                *guards,
                or_(
                    EvaluationRun.status.in_(tuple(claimable_statuses)),
                    and_(
                        EvaluationRun.status == "running",
                        or_(
                            EvaluationRun.heartbeat_at.is_(None),
                            EvaluationRun.heartbeat_at < stale_before,
                        ),
                    ),
                ),
            )
            .values(
                status="running",
                execution_token=token,
                heartbeat_at=now,
                started_at=func.coalesce(EvaluationRun.started_at, now),
                error_summary=None,
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.commit()
        return getattr(result, "rowcount", 0) == 1

    async def renew_lease(self, run_id: int, *, token: str) -> bool:
        """Heartbeat that succeeds only while ``token`` still owns the running run.

        In PostgreSQL the row lock taken here is held until the caller commits,
        so a concurrent claim waits and then re-evaluates its condition.
        """

        result = await self.session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                EvaluationRun.execution_token == token,
                EvaluationRun.status == "running",
            )
            .values(heartbeat_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        return getattr(result, "rowcount", 0) == 1

    async def record_corpus_version(self, run_id: int, *, token: str, corpus_version: str) -> bool:
        """Record the corpus a run evaluates, only if ``token`` still owns the running run.

        The lease check and the write are one conditional UPDATE: a worker
        that lost the run cannot change the corpus version of the run another
        execution took over (and may already have completed).
        """

        result = await self.session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                EvaluationRun.execution_token == token,
                EvaluationRun.status == "running",
            )
            .values(corpus_version=corpus_version, heartbeat_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        return getattr(result, "rowcount", 0) == 1

    async def release_run(
        self, run_id: int, *, token: str, status: str, error_summary: str | None
    ) -> bool:
        """End an execution with ``status`` if ``token`` still owns it."""

        result = await self.session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                EvaluationRun.execution_token == token,
                EvaluationRun.status == "running",
            )
            .values(
                status=status,
                dispatch_after=EvaluationRun.dispatch_after if status == "interrupted" else None,
                error_summary=error_summary,
                heartbeat_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.commit()
        return getattr(result, "rowcount", 0) == 1

    async def refresh(self, run: EvaluationRun) -> None:
        await self.session.refresh(run)

    async def invalidate_completed_results(self, run_id: int) -> int:
        """Make a run's completed checkpoints non-reusable (they are kept for audit).

        Resume reuses only ``completed`` checkpoints; ``invalidated`` ones are
        measured again. The caller holds the run's lease.
        """

        result = await self.session.execute(
            update(EvaluationQuestionResult)
            .where(
                EvaluationQuestionResult.evaluation_run_id == run_id,
                EvaluationQuestionResult.status == "completed",
            )
            .values(status="invalidated", error_type="corpus_changed")
            .execution_options(synchronize_session=False)
        )
        await self.session.execute(
            update(EvaluationRun)
            .where(EvaluationRun.id == run_id)
            .values(completed_question_count=0)
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def interrupt_stale_running_runs(
        self, *, stale_before: datetime, error_summary: str
    ) -> list[int]:
        """Mark runs whose worker stopped heartbeating ``interrupted``, atomically.

        One conditional UPDATE: a run is changed only if it is still
        ``running`` with a stale heartbeat when the row is written. On
        PostgreSQL an UPDATE that waited for a concurrent writer re-checks the
        condition against the committed row, so a run that was re-claimed,
        renewed or finished in the meantime is left alone. The token is
        cleared: no execution owns an interrupted run.
        """

        result = await self.session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.status == "running",
                or_(
                    EvaluationRun.heartbeat_at.is_(None),
                    EvaluationRun.heartbeat_at < stale_before,
                ),
            )
            .values(status="interrupted", error_summary=error_summary, execution_token=None)
            .returning(EvaluationRun.id)
            .execution_options(synchronize_session="fetch")
        )
        interrupted = [int(run_id) for run_id in result.scalars()]
        await self.session.commit()
        return interrupted

    async def commit(self) -> None:
        await self.session.commit()

    async def rollback(self) -> None:
        await self.session.rollback()


class ExperimentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, experiment: Experiment) -> Experiment:
        self.session.add(experiment)
        await self.session.flush()
        return experiment

    async def list(self, *, limit: int = 100) -> list[Experiment]:
        result = await self.session.execute(
            select(Experiment).order_by(Experiment.created_at.desc()).limit(limit)
        )
        return list(result.scalars())

    async def get(self, experiment_id: int) -> Experiment | None:
        return await self.session.get(Experiment, experiment_id)

    async def start(self, experiment: Experiment) -> None:
        experiment.status = "running"
        experiment.started_at = datetime.now(UTC)
        experiment.finished_at = None
        await self.session.flush()

    async def finish(
        self,
        experiment: Experiment,
        *,
        conclusion: str,
        artifact_path: str,
        status: str = "completed",
    ) -> None:
        experiment.status = status
        experiment.finished_at = datetime.now(UTC)
        experiment.conclusion = conclusion
        experiment.artifact_path = artifact_path
        await self.session.flush()

    async def commit(self) -> None:
        await self.session.commit()


_QUESTION_FIELDS = (
    "question",
    "query_type",
    "expected_document_ids",
    "expected_chunk_ids",
    "expected_answer_points",
    "expected_filters",
    "should_refuse",
    "difficulty",
    "category",
    "created_by",
    "verified",
)


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value))
