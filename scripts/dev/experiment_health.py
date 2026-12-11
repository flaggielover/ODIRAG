"""Health check for the local experiment stack: dependencies and migrations.

Uses the API's own HealthService (database, Redis, Qdrant) and checks that
the database schema is at the Alembic head. Prints JSON; never prints URLs or
credentials. Exit 0 when everything is healthy, 1 otherwise.

Usage (repo root):  python scripts/dev/experiment_health.py
"""

from __future__ import annotations

# ruff: noqa: E402, I001

import asyncio
import json
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from app.config import Settings
from app.database.session import DatabaseManager
from app.services.health import HealthService


async def _run() -> int:
    settings = Settings()
    heads = ScriptDirectory.from_config(Config(str(BACKEND_ROOT / "alembic.ini"))).get_heads()
    database = DatabaseManager(settings)
    try:
        async with database.session_factory() as session:
            health = await HealthService(session, settings).check()
            try:
                current = (
                    (await session.execute(text("SELECT version_num FROM alembic_version")))
                    .scalars()
                    .all()
                )
            except Exception as exc:  # table missing: not migrated
                current = []
                migration_error = type(exc).__name__
            else:
                migration_error = None
    finally:
        await database.dispose()
    migrations = {
        "head": sorted(heads),
        "current": sorted(current),
        "at_head": sorted(current) == sorted(heads),
        "error": migration_error,
    }
    report = {
        "environment": settings.environment,
        "status": health.status,
        "dependencies": {
            name: dependency.model_dump(mode="json")
            for name, dependency in health.dependencies.items()
        },
        "migrations": migrations,
        "providers": {
            "vector_store": settings.vector_store_provider,
            "embedding": settings.embedding_provider,
            "untrusted_content_mode": settings.untrusted_content_mode,
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if health.status == "healthy" and migrations["at_head"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
