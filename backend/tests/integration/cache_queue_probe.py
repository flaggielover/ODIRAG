"""Exercise the live cache separately from the web application's object graph."""

import asyncio
import os
import sys
import uuid

from app.cache import RedisEmbeddingCache
from app.providers import ProviderUnavailableError


async def healthy() -> None:
    cache = RedisEmbeddingCache(os.environ["ODIRAG_TEST_REDIS_URL"])
    key = f"burst-{uuid.uuid4().hex}"
    client = cache._client()
    pool = client.connection_pool
    try:
        await cache.set(key, [1.0])
        held = [await pool.get_connection() for _ in range(16)]
        reads = [asyncio.create_task(cache.get(key)) for _ in range(64)]
        await asyncio.sleep(0.005)
        for connection in held:
            await pool.release(connection)
        assert await asyncio.gather(*reads) == [[1.0]] * 64
        assert not pool._in_use_connections
    finally:
        await client.delete(key)
        await cache.close()


async def probe(failure: str) -> None:
    from redis.exceptions import OutOfMemoryError, ResponseError

    cache = RedisEmbeddingCache(os.environ["ODIRAG_TEST_REDIS_URL"])
    client = cache._client()
    key = f"healthy-{uuid.uuid4().hex}"
    other = key + "-other"
    count = 8 if failure == "oom" else 1
    entered = asyncio.Event()
    release = asyncio.Event()
    original = client.get

    async def read(name):
        if name == other:
            entered.set()
            await release.wait()
        return await original(name)

    async def full(*args, **kwargs):
        # Do not modify maxmemory on a shared Redis server.
        entered.set()
        await release.wait()
        raise OutOfMemoryError("maxmemory")

    try:
        await cache.set(key, [1.0])
        await client.lpush(other, "not a vector")
        client.get = read
        client.set = full
        async with asyncio.timeout(2):
            faults = [
                asyncio.create_task(
                    cache.set(other, [1.0]) if failure == "oom" else cache.get(other)
                )
                for _ in range(count)
            ]
            await entered.wait()
            reads = [asyncio.create_task(cache.get(key)) for _ in range(64 - count)]
            await asyncio.sleep(0)
            assert cache._loop_client()._slots.locked()
            if failure == "cancel":
                faults[0].cancel()
            release.set()
            results = await asyncio.gather(*faults, *reads, return_exceptions=True)
        for result in results[:count]:
            if failure == "cancel":
                assert isinstance(result, asyncio.CancelledError)
            else:
                assert isinstance(result, ProviderUnavailableError)
                assert isinstance(
                    result.__cause__, OutOfMemoryError if failure == "oom" else ResponseError
                )
        assert results[count:] == [[1.0]] * (64 - count)
        assert not client.connection_pool._in_use_connections
        assert await cache.get(key) == [1.0]
    finally:
        release.set()
        await client.delete(key, other)
        await cache.close()


if __name__ == "__main__":
    asyncio.run(healthy() if sys.argv[1] == "healthy" else probe(sys.argv[1]))
