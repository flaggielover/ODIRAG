"""A timed-out database health check must not break the caller's session.

The alerts endpoint and the monitoring task run the health check and then
keep using the same session. Before the fix, a database probe cancelled
mid-query by the dependency timeout left that session's transaction invalid
and the next query raised PendingRollbackError (seen as a flaky 500 from
/api/system/alerts on PostgreSQL). The slow database is simulated with
pg_sleep, so the test needs PostgreSQL.
"""

from __future__ import annotations

import os

import pytest
from fastapi import FastAPI
from sqlalchemy import text

import app.services.health as health_module
from app.services.health import HealthService

pytestmark = pytest.mark.skipif(
    not os.environ.get("ODIRAG_TEST_POSTGRES_URL"), reason="needs PostgreSQL (pg_sleep)"
)


async def test_timed_out_database_probe_leaves_the_session_usable(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = app.state.settings
    monkeypatch.setattr(settings, "dependency_timeout_seconds", 0.1)
    # The probe's query takes 0.5 s: the 0.1 s timeout cancels it mid-flight.
    monkeypatch.setattr(health_module, "text", lambda _sql: text("SELECT pg_sleep(0.5)"))
    async with app.state.database.session_factory() as session:
        await session.execute(text("SELECT 1"))  # the caller's transaction is open
        health = await HealthService(session, settings).check()
        assert health.dependencies["database"].status == "unavailable"
        assert (await session.execute(text("SELECT 2"))).scalar() == 2
