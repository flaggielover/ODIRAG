from __future__ import annotations

import sqlite3
import uuid
import weakref
from collections.abc import AsyncIterator, Callable
from functools import cached_property
from typing import TypeVar, overload

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool

from app.config import Settings
from app.database.base import Base

_Cursor = TypeVar("_Cursor", bound=sqlite3.Cursor)


class _SQLiteConnection(sqlite3.Connection):
    """Finalize interrupted statements on the driver thread before closing.

    SQLAlchemy 2.0 + aiosqlite may invalidate a connection without closing a
    cancelled RETURNING cursor (upstream #13831). SQLite defers releasing its
    locks while the traceback keeps that statement alive. Track only live
    cursors and close them at the connection boundary, even on cancellation.
    """

    @cached_property
    def _cursors(self) -> weakref.WeakSet[sqlite3.Cursor]:
        return weakref.WeakSet()

    @overload
    def cursor(self, factory: None = None) -> sqlite3.Cursor: ...

    @overload
    def cursor(self, factory: Callable[[sqlite3.Connection], _Cursor]) -> _Cursor: ...

    def cursor(
        self, factory: Callable[[sqlite3.Connection], sqlite3.Cursor] | None = None
    ) -> sqlite3.Cursor:
        cursor = super().cursor() if factory is None else super().cursor(factory)
        self._cursors.add(cursor)
        return cursor

    def close(self) -> None:
        try:
            for cursor in list(self._cursors):
                cursor.close()
            self._cursors.clear()
        finally:
            super().close()


class DatabaseManager:
    """Owns SQLAlchemy engines and session factories for one application instance."""

    def __init__(self, settings: Settings) -> None:
        engine_options: dict[str, object] = {
            "echo": settings.database_echo,
            "pool_pre_ping": True,
        }
        url = make_url(settings.database_url)
        self._anchor: sqlite3.Connection | None = None
        if url.get_backend_name() == "sqlite" and url.database in (None, "", ":memory:"):
            # StaticPool hands concurrent transactions the *same* connection.
            # SQLite's memdb VFS shares the database, not the transaction.
            # Keep it alive even if cancellation invalidates the last checkout.
            name = f"file:/odirag-{uuid.uuid4().hex}"
            self._anchor = sqlite3.connect(f"{name}?vfs=memdb", uri=True, check_same_thread=False)
            url = url.set(database=name).update_query_dict({"vfs": "memdb", "uri": "true"})
            engine_options["poolclass"] = AsyncAdaptedQueuePool
        if url.get_backend_name() != "sqlite" or self._anchor is not None:
            engine_options.update(
                pool_size=settings.database_pool_size,
                max_overflow=settings.database_max_overflow,
            )
        if url.drivername == "sqlite+aiosqlite":
            engine_options["connect_args"] = {"factory": _SQLiteConnection}
        self.async_engine: AsyncEngine = create_async_engine(
            url,
            **engine_options,
        )
        if url.drivername == "sqlite+aiosqlite":
            from app.repositories.attachment_snapshot import digest

            @event.listens_for(self.async_engine.sync_engine, "connect")
            def register_digest(connection: sqlite3.Connection, record: object) -> None:
                connection.create_function("odirag_sha256", 1, digest, deterministic=True)

        self.session_factory = async_sessionmaker(
            bind=self.async_engine,
            expire_on_commit=False,
            class_=AsyncSession,
            autoflush=False,
        )
        self._sync_database_url = (
            url.set(drivername="sqlite+pysqlite").render_as_string()
            if self._anchor is not None
            else settings.sync_database_url
        )
        self._database_echo = settings.database_echo
        self._sync_engine: Engine | None = None

    @property
    def sync_engine(self) -> Engine:
        if self._sync_engine is None:
            options: dict[str, object] = {
                "echo": self._database_echo,
                "pool_pre_ping": True,
            }
            self._sync_engine = create_engine(self._sync_database_url, **options)
        return self._sync_engine

    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as db_session:
            try:
                yield db_session
            except Exception:
                await db_session.rollback()
                raise

    async def create_schema(self) -> None:
        async with self.async_engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    async def dispose(self) -> None:
        await self.async_engine.dispose()
        if self._sync_engine is not None:
            self._sync_engine.dispose()
        if self._anchor is not None:
            self._anchor.close()
