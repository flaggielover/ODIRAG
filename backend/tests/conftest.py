from __future__ import annotations

import gc
import itertools
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
import pytest
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app

# Optional: run the suite against a real PostgreSQL server instead of in-memory
# SQLite. Set ODIRAG_TEST_POSTGRES_URL to an admin connection URL (for example
# postgresql://postgres:postgres@127.0.0.1:5432/postgres); every test then gets
# its own freshly created database, dropped at the end of the session. Unset,
# nothing changes. See scripts/dev/pg_integration.sh.
_POSTGRES_ADMIN_URL = os.environ.get("ODIRAG_TEST_POSTGRES_URL", "").strip()
_created_databases: list[str] = []


def _admin_dsn() -> str:
    return _POSTGRES_ADMIN_URL.replace("postgresql+asyncpg://", "postgresql://", 1)


def _test_database_url() -> str:
    if not _POSTGRES_ADMIN_URL:
        return "sqlite+aiosqlite:///:memory:"
    import psycopg
    from psycopg import sql

    name = f"odirag_test_{uuid.uuid4().hex[:16]}"
    with psycopg.connect(_admin_dsn(), autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    _created_databases.append(name)
    parts = urlsplit(_admin_dsn())
    return urlunsplit(("postgresql+asyncpg", parts.netloc, f"/{name}", "", ""))


# Full (generation 2) garbage collections run between tests, never inside one. They stop
# the whole process, event loop included, for 0.2-0.7 s late in the suite, which is longer
# than the real deadlines some tests check (0.25 s for the embedding cache). The heap
# grows because every test application leaves its SQL dialect, and through the engine
# listeners its metrics, in the ORM's compiled-statement caches; a deployed process
# builds one application only.
_TESTS_PER_FULL_COLLECTION = 100
_finished_tests = itertools.count(1)


def pytest_collection_finish() -> None:
    gc.collect()
    gc.freeze()  # the collected tests live as long as the process
    young, middle, _ = gc.get_threshold()
    gc.set_threshold(young, middle, 1_000_000)


def pytest_runtest_logfinish() -> None:
    if next(_finished_tests) % _TESTS_PER_FULL_COLLECTION == 0:
        gc.collect()


@pytest.fixture(scope="session", autouse=True)
def _drop_postgres_test_databases() -> Iterator[None]:
    yield
    if not _POSTGRES_ADMIN_URL or not _created_databases:
        return
    import psycopg
    from psycopg import sql

    with psycopg.connect(_admin_dsn(), autocommit=True) as connection:
        for name in _created_databases:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


@pytest.fixture(autouse=True)
def _isolate_from_ambient_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings read ODIRAG_* variables (and backend/.env): tests must not
    depend on the shell they run in. A migration step that exported
    ODIRAG_BOOTSTRAP_ADMIN=false once made every login in the suite fail.
    ODIRAG_TEST_* variables configure the harness itself and are kept."""

    for name in list(os.environ):
        if name.startswith("ODIRAG_") and not name.startswith("ODIRAG_TEST_"):
            monkeypatch.delenv(name)


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=_test_database_url(),
        redis_url="redis://127.0.0.1:1/0",
        qdrant_url="http://127.0.0.1:1",
        # Redis and Qdrant point at port 1 and are refused at once, so a longer
        # timeout costs nothing; 0.1 s was shorter than one full (generation 2)
        # garbage collection of the test process (measured 180-300 ms), so the
        # database probe of the health tests timed out whenever one landed in it.
        dependency_timeout_seconds=1.0,
        health_check_qdrant=False,
        jwt_secret_key="test-jwt-secret-that-is-longer-than-thirty-two-characters",
        admin_username="admin",
        admin_password="correct horse battery staple",
        auto_create_schema=True,
        log_json=False,
        data_dir=Path(".test-data"),
        embedding_provider="deterministic",
        embedding_cache_provider="memory",
        embedding_dimensions=8,
        embedding_version="test-v1",
        vector_store_provider="memory",
        rerank_provider="deterministic",
        answer_provider="extractive",
        coze_enabled=False,
        coze_legacy_api_url=None,
        coze_batch_api_url=None,
        coze_api_token=None,
        coze_default_contract="batch_crawl",
        bm25_snapshot_path=Path(f".test-data/{uuid.uuid4()}-bm25.json"),
        evaluation_artifact_dir=Path(f".test-data/{uuid.uuid4()}-evaluation-runs"),
        experiment_artifact_dir=Path(f".test-data/{uuid.uuid4()}-experiment-runs"),
    )


@pytest.fixture
async def app(test_settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(test_settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as test_client:
        yield test_client


@pytest.fixture
async def auth_headers(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct horse battery staple"},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
