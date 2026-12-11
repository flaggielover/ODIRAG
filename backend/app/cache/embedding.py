from __future__ import annotations

import asyncio
import json
import weakref
from collections.abc import Sequence
from typing import Protocol

from redis.asyncio import Redis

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


class RedisEmbeddingCache:
    """Redis-backed vector cache.

    One client (and connection pool) is kept per event loop: a client opened
    per call paid a new TCP connection for every read and write. Clients are
    held weakly by loop, so a runtime used from several loops (tests, one
    ``asyncio.run`` per Celery task) never shares a connection across loops.
    """

    def __init__(self, redis_url: str, *, ttl_seconds: int = 30 * 24 * 3600) -> None:
        self.redis_url = redis_url
        self.ttl_seconds = ttl_seconds
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Redis] = (
            weakref.WeakKeyDictionary()
        )

    def _client(self) -> Redis:
        loop = asyncio.get_running_loop()
        client = self._clients.get(loop)
        if client is None:
            client = Redis.from_url(self.redis_url, decode_responses=True)
            self._clients[loop] = client
        return client

    async def get(self, key: str) -> list[float] | None:
        try:
            value = await self._client().get(key)
        except Exception as exc:
            raise ProviderUnavailableError("redis_embedding_cache", str(exc)) from exc
        return _decode(value)

    async def get_many(self, keys: Sequence[str]) -> list[list[float] | None]:
        if not keys:
            return []
        try:
            values = await self._client().mget(list(keys))
        except Exception as exc:
            raise ProviderUnavailableError("redis_embedding_cache", str(exc)) from exc
        return [_decode(value) for value in values]

    async def set(self, key: str, vector: list[float]) -> None:
        try:
            await self._client().set(key, json.dumps(vector), ex=self.ttl_seconds)
        except Exception as exc:
            raise ProviderUnavailableError("redis_embedding_cache", str(exc)) from exc

    async def set_many(self, items: Sequence[tuple[str, list[float]]]) -> None:
        if not items:
            return
        try:
            async with self._client().pipeline(transaction=False) as pipeline:
                for key, vector in items:
                    pipeline.set(key, json.dumps(vector), ex=self.ttl_seconds)
                await pipeline.execute()
        except Exception as exc:
            raise ProviderUnavailableError("redis_embedding_cache", str(exc)) from exc

    async def close(self) -> None:
        """Close the client of the running loop (clients of other loops are dropped)."""

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        client = self._clients.pop(loop, None)
        if client is not None:
            await client.aclose()


def _decode(value: str | None) -> list[float] | None:
    if value is None:
        return None
    payload = json.loads(value)
    if not isinstance(payload, list):
        return None
    return [float(item) for item in payload]
