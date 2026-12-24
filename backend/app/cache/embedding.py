from __future__ import annotations

import asyncio
import json
import math
import weakref
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from redis.asyncio import BlockingConnectionPool
from redis.asyncio import Redis as RedisClient
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.providers import ProviderUnavailableError


class EmbeddingCache(Protocol):
    async def get(self, key: str) -> list[float] | None: ...

    async def set(self, key: str, vector: list[float]) -> None: ...


async def get_many(cache: EmbeddingCache, keys: Sequence[str]) -> list[list[float] | None]:
    """Read several keys in one round trip when the cache supports it."""

    batch = getattr(cache, "get_many", None)
    if batch is not None:
        values: list[list[float] | None] = await batch(keys)
        return values
    return [await cache.get(key) for key in keys]


async def set_many(cache: EmbeddingCache, items: Sequence[tuple[str, list[float]]]) -> None:
    """Write several keys in one round trip when the cache supports it."""

    batch = getattr(cache, "set_many", None)
    if batch is not None:
        await batch(items)
        return
    for key, vector in items:
        await cache.set(key, vector)


class InMemoryEmbeddingCache:
    def __init__(self) -> None:
        self.values: dict[str, list[float]] = {}

    async def get(self, key: str) -> list[float] | None:
        value = self.values.get(key)
        return list(value) if value is not None else None

    async def set(self, key: str, vector: list[float]) -> None:
        self.values[key] = list(vector)


_POOL_SIZE = 16


class Redis:
    """Build a cache client that owns its bounded pool and closes it on aclose."""

    @staticmethod
    def from_url(redis_url: str, *, timeout_seconds: float) -> RedisClient:
        # redis-py gives URL options priority over kwargs. A shared Redis
        # URL must not override the optional embedding cache's own budget.
        parts = urlsplit(redis_url)
        reserved = {
            "socket_connect_timeout",
            "socket_timeout",
            "max_connections",
            "timeout",
            "retry_on_timeout",
        }
        query = [
            (k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in reserved
        ]
        url = urlunsplit(parts._replace(query=urlencode(query)))
        pool = BlockingConnectionPool.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=timeout_seconds,
            socket_timeout=timeout_seconds,
            retry_on_timeout=False,
            max_connections=_POOL_SIZE,
            timeout=timeout_seconds / 2,  # reserve time for actual I/O
        )
        return RedisClient.from_pool(pool)


class _LoopClient:
    """Keep queued operations from reconnecting sockets lost by the active batch."""

    def __init__(self, client: RedisClient) -> None:
        self.client = client
        self._slots = asyncio.BoundedSemaphore(_POOL_SIZE)
        self._generation = 0

    @asynccontextmanager
    async def checkout(
        self, wait_seconds: float, budget: asyncio.Timeout
    ) -> AsyncIterator[RedisClient]:
        generation = self._generation
        async with asyncio.timeout(wait_seconds):
            await self._slots.acquire()
        try:
            if generation != self._generation:
                raise ConnectionError("cache connection failed while queued")
            try:
                yield self.client
            except asyncio.CancelledError:
                # Only our own deadline signals slow I/O. Caller cancellation
                # says nothing about the health of unrelated queued requests.
                if budget.expired():
                    self._generation += 1
                raise
            except (RedisConnectionError, RedisTimeoutError, OSError):
                # redis-py releases its socket before propagating I/O failure.
                # Invalidate earlier waiters before releasing our own slot.
                # The next independent request can probe Redis immediately.
                self._generation += 1
                raise
        finally:
            self._slots.release()


class RedisEmbeddingCache:
    """Redis-backed vector cache.

    One client (and connection pool) is kept per event loop: a client opened
    per call paid a new TCP connection for every read and write. Clients are
    held weakly by loop, so a runtime used from several loops (tests, one
    ``asyncio.run`` per Celery task) never shares a connection across loops.
    """

    def __init__(
        self, redis_url: str, *, ttl_seconds: int = 30 * 24 * 3600, timeout_seconds: float = 0.25
    ) -> None:
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("cache timeout must be positive and finite")
        self.redis_url = redis_url
        self.timeout_seconds = timeout_seconds
        self.ttl_seconds = ttl_seconds
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _LoopClient] = (
            weakref.WeakKeyDictionary()
        )

    def _loop_client(self) -> _LoopClient:
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None:
            client = _LoopClient(
                Redis.from_url(self.redis_url, timeout_seconds=self.timeout_seconds)
            )
            self._clients[loop] = client
        return client

    def _client(self) -> RedisClient:
        return self._loop_client().client

    @asynccontextmanager
    async def _operation(self) -> AsyncIterator[RedisClient]:
        # Include checkout, DNS, handshake, writes and the complete reply.
        try:
            async with asyncio.timeout(self.timeout_seconds) as budget:
                async with self._loop_client().checkout(self.timeout_seconds / 2, budget) as client:
                    yield client
        except Exception as exc:
            raise ProviderUnavailableError("redis_embedding_cache", type(exc).__name__) from exc

    async def get(self, key: str) -> list[float] | None:
        async with self._operation() as client:
            return _decode(await client.get(key))

    async def get_many(self, keys: Sequence[str]) -> list[list[float] | None]:
        if not keys:
            return []
        async with self._operation() as client:
            return [_decode(value) for value in await client.mget(list(keys))]

    async def set(self, key: str, vector: list[float]) -> None:
        async with self._operation() as client:
            await client.set(key, json.dumps(vector), ex=self.ttl_seconds)

    async def set_many(self, items: Sequence[tuple[str, list[float]]]) -> None:
        if not items:
            return
        async with self._operation() as client, client.pipeline(transaction=False) as pipeline:
            for key, vector in items:
                pipeline.set(key, json.dumps(vector), ex=self.ttl_seconds)
            await pipeline.execute()

    async def close(self) -> None:
        """Close the client of the running loop (clients of other loops are dropped)."""

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        state = self._clients.pop(loop, None)
        if state is not None:
            await state.client.aclose()


def _decode(value: str | None) -> list[float] | None:
    if value is None:
        return None
    payload = json.loads(value)
    if not isinstance(payload, list):
        return None
    return [float(item) for item in payload]
