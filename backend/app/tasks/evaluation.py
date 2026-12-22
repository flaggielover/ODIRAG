from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import get_settings
from app.database.session import DatabaseManager
from app.runtime import build_application_runtime
from app.tasks.celery_app import celery_app


@celery_app.task(name="odirag.evaluation.execute")  # type: ignore[untyped-decorator]
def execute_evaluation(
    run_id: int,
    *,
    concurrency: int = 1,
    case_timeout_seconds: float | None = 120.0,
    max_attempts: int = 2,
    generation: int = 0,
) -> dict[str, Any]:
    return asyncio.run(
        _execute(
            run_id,
            concurrency=concurrency,
            case_timeout_seconds=case_timeout_seconds,
            max_attempts=max_attempts,
            generation=generation,
        )
    )


@celery_app.task(name="odirag.evaluation.mark_stale")  # type: ignore[untyped-decorator]
def mark_stale_evaluations() -> dict[str, list[int]]:
    return asyncio.run(_mark_stale())


async def _execute(
    run_id: int,
    *,
    concurrency: int,
    case_timeout_seconds: float | None,
    max_attempts: int,
    generation: int = 0,
) -> dict[str, Any]:
    # Imported lazily: the route module pulls in FastAPI dependencies that a
    # worker importing celery_app does not otherwise need.
    from app.api.routes.chat import get_chat_service
    from app.api.routes.evaluations import build_evaluation_service
    from app.services.chat import ChatService
    from app.services.evaluation import (
        EvaluationExecutionOptions,
        EvaluationNotClaimableError,
    )
    from app.services.evaluation_dispatch import reject_invalid_dispatch

    settings = get_settings()
    database = DatabaseManager(settings)
    runtime = build_application_runtime(settings)

    @asynccontextmanager
    async def chat_service_per_case() -> AsyncIterator[ChatService]:
        # One session per question so concurrent cases never share a session.
        async with database.session_factory() as case_session:
            yield get_chat_service(case_session, settings, runtime)

    try:
        async with database.session_factory() as session:
            service = build_evaluation_service(
                session, settings, runtime, chat_service_factory=chat_service_per_case
            )
            options = EvaluationExecutionOptions(
                concurrency=concurrency,
                case_timeout_seconds=case_timeout_seconds,
                max_attempts=max_attempts,
            )
            try:
                run = await service.resume(run_id, options=options, generation=generation)
            except EvaluationNotClaimableError:
                # Redelivered message (acks_late) or a second resume while a
                # live worker owns the run: nothing to do, nothing changed.
                return {"run_id": run_id, "status": "skipped_not_claimable"}
            except ValueError:
                await reject_invalid_dispatch(session, run_id, generation)
                raise
            return {
                "run_id": run.id,
                "status": run.status,
                "completed": run.completed_question_count,
                "failed": run.failed_question_count,
            }
    finally:
        await runtime.close()
        await database.dispose()


async def _mark_stale() -> dict[str, list[int]]:
    from app.api.routes.evaluations import build_evaluation_service

    settings = get_settings()
    database = DatabaseManager(settings)
    runtime = build_application_runtime(settings)
    try:
        async with database.session_factory() as session:
            service = build_evaluation_service(session, settings, runtime)
            cutoff = datetime.now(UTC) - timedelta(seconds=settings.evaluation_stale_after_seconds)
            return {"interrupted": await service.mark_stale_runs_interrupted(stale_before=cutoff)}
    finally:
        await runtime.close()
        await database.dispose()


@celery_app.task(name="odirag.evaluation.recover")  # type: ignore[untyped-decorator]
def recover_evaluations() -> list[int]:
    return asyncio.run(_recover())


async def _recover() -> list[int]:
    from app.services.evaluation_dispatch import recover_dispatches

    database = DatabaseManager(get_settings())
    try:
        async with database.session_factory() as session:
            return await recover_dispatches(session)
    finally:
        await database.dispose()
