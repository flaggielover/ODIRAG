"""The run row is the outbox. Only a worker claim stops re-publication."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EvaluationRun
from app.repositories.evaluation import DISPATCH_INTERVAL
from app.tasks.celery_app import celery_app, outbox_publish

_logger = structlog.get_logger(__name__)


# A wedged DNS resolver or a trickling broker can outlive socket timeouts.
# Never let a 32-item sweep consume the entire 60-second reservation, or
# spawn an unbounded number of publishers. Late sends are generation-fenced.
_publish_slots = threading.BoundedSemaphore(4)


def publish(run_id: int, generation: int, options: dict[str, Any]) -> None:
    if not _publish_slots.acquire(blocking=False):
        _logger.warning("evaluation_publish_busy", run_id=run_id)
        return
    worker = threading.Thread(target=_send, args=(run_id, generation, options), daemon=True)
    try:
        worker.start()
    except RuntimeError:
        _publish_slots.release()
        _logger.warning("evaluation_publish_busy", run_id=run_id)
        return
    worker.join(timeout=1.0)
    if worker.is_alive():
        _logger.warning("evaluation_publish_timeout", run_id=run_id)


def _send(run_id: int, generation: int, options: dict[str, Any]) -> None:
    kwargs = dict(options)
    if generation:
        kwargs["generation"] = generation
    flag = outbox_publish.set(True)
    try:
        celery_app.send_task("odirag.evaluation.execute", args=[run_id], kwargs=kwargs)
    except Exception as exc:
        # The broker may have accepted the message even though the reply
        # was lost. Leave the durable intent in place in either case.
        _logger.warning("evaluation_publish_deferred", run_id=run_id, error_type=type(exc).__name__)
    finally:
        outbox_publish.reset(flag)
        _publish_slots.release()


async def queue_resume(session: AsyncSession, run: EvaluationRun, options: dict[str, Any]) -> bool:
    result = await session.execute(
        update(EvaluationRun)
        .where(
            EvaluationRun.id == run.id,
            EvaluationRun.status == run.status,
            EvaluationRun.dispatch_generation == run.dispatch_generation,
        )
        .values(
            status="queued",
            config_json={**run.config_json, "dispatch_options": options},
            dispatch_generation=run.dispatch_generation + 1,
            dispatch_after=datetime.now(UTC) + DISPATCH_INTERVAL,
            error_summary=None,
        )
        .execution_options(synchronize_session=False)
    )
    await session.refresh(run)
    await session.commit()
    return getattr(result, "rowcount", 0) == 1


async def recover_dispatches(session: AsyncSession) -> list[int]:
    """Reserve a bounded batch before touching the network, including after a crash."""
    now = datetime.now(UTC)
    due = (
        EvaluationRun.dispatch_after <= now,
        EvaluationRun.status.in_(("queued", "interrupted")),
    )
    ids = (
        select(EvaluationRun.id)
        .where(*due)
        .order_by(EvaluationRun.dispatch_after, EvaluationRun.id)
        .limit(32)
    )
    result = await session.execute(
        update(EvaluationRun)
        .where(*due, EvaluationRun.id.in_(ids))
        .values(dispatch_after=now + DISPATCH_INTERVAL)
        .returning(EvaluationRun.id, EvaluationRun.dispatch_generation, EvaluationRun.config_json)
        .execution_options(synchronize_session=False)
    )
    rows = result.all()
    await session.commit()
    for run_id, generation, config in rows:
        await asyncio.to_thread(publish, run_id, generation, config["dispatch_options"])
    return [row[0] for row in rows]


async def reject_invalid_dispatch(session: AsyncSession, run_id: int, generation: int) -> None:
    """A permanent pre-claim validation error needs attention, not repeated delivery."""
    await session.rollback()
    await session.execute(
        update(EvaluationRun)
        .where(
            EvaluationRun.id == run_id,
            EvaluationRun.dispatch_generation == generation,
            EvaluationRun.status.in_(("queued", "interrupted")),
        )
        .values(
            status="failed",
            dispatch_after=None,
            error_summary="invalid evaluation snapshot or execution options",
        )
    )
    await session.commit()
