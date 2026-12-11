"""RedisEmbeddingCache against a real Redis server.

Skipped unless ODIRAG_TEST_REDIS_URL points at a disposable Redis (the
PostgreSQL integration workflow provides one). Keys use a random prefix and
are deleted afterwards; the database is never flushed.
"""

from __future__ import annotations

import os
import uuid

import pytest
from redis.asyncio import Redis

from app.cache import RedisEmbeddingCache
from app.embedding import DeterministicEmbeddingProvider
from app.embedding.batcher import EmbeddingBatcher

REDIS_URL = os.environ.get("ODIRAG_TEST_REDIS_URL")

pytestmark = pytest.mark.skipif(not REDIS_URL, reason="ODIRAG_TEST_REDIS_URL is not set")


async def test_round_trips_on_a_real_server() -> None:
    assert REDIS_URL is not None
    prefix = f"odirag-test:{uuid.uuid4().hex}:"
    admin = Redis.from_url(REDIS_URL, decode_responses=True)
    cache = RedisEmbeddingCache(REDIS_URL, ttl_seconds=120)
    try:
        await cache.set(prefix + "a", [0.5, -1.0])
        assert await cache.get(prefix + "a") == [0.5, -1.0]
        assert await cache.get(prefix + "missing") is None
        await cache.set_many([(prefix + "b", [1.0]), (prefix + "c", [2.0, 3.0])])
        assert await cache.get_many([prefix + "c", prefix + "missing", prefix + "a"]) == [
            [2.0, 3.0],
            None,
            [0.5, -1.0],
        ]
        assert await cache.get_many([]) == []
        ttl = await admin.ttl(prefix + "c")
        assert 0 < ttl <= 120
        await admin.set(prefix + "not-a-list", '{"x": 1}')
        assert await cache.get(prefix + "not-a-list") is None

        provider = DeterministicEmbeddingProvider(dimensions=16)
        batcher = EmbeddingBatcher(provider, cache, batch_size=3, version=prefix)
        texts = [f"条款{index}" for index in range(7)]
        cold = await batcher.embed(texts)
        warm = await batcher.embed(texts)
        assert (cold.embedded_count, warm.cache_hits) == (7, 7)
        assert warm.vectors == cold.vectors
    finally:
        await cache.close()
        keys = [key async for key in admin.scan_iter(match=f"embedding:*{prefix}*")]
        keys += [key async for key in admin.scan_iter(match=prefix + "*")]
        if keys:
            await admin.delete(*keys)
        await admin.aclose()
