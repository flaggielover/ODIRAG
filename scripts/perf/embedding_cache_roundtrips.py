"""Offline benchmark of the Redis embedding cache paths.

Measures, against a real Redis server (``--redis-url``, loopback only):

* query path: CachedQueryEmbeddingProvider.embed_query on a warm cache key
  (one cache read per call, as on every chat request);
* indexing path: EmbeddingBatcher.embed over N texts, cold (all misses:
  N reads + N writes) and warm (N reads).

The embedding provider is the deterministic local one, so the numbers are
cache round-trip cost only, on this machine's loopback network; a remote
Redis adds its network round trip to every call.

Safety: the benchmark never flushes or scans the database. Every key it
writes carries a random per-run namespace, is recorded before it is
written, expires after an hour, and exactly those keys are deleted when the
run ends, also when it fails. The URL's host must parse as loopback. Use a
disposable Redis database all the same. Usage:

    python scripts/perf/embedding_cache_roundtrips.py --redis-url redis://127.0.0.1:56379/15
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import statistics
import sys
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from redis.asyncio import Redis

from app.cache import RedisEmbeddingCache
from app.embedding import CachedQueryEmbeddingProvider, DeterministicEmbeddingProvider
from app.embedding.batcher import EmbeddingBatcher

KEY_TTL_SECONDS = 3600  # bounds what a killed run can leave behind
_DELETE_CHUNK = 500


def validate_redis_url(redis_url: str) -> str:
    """Accept only redis:// or rediss:// URLs whose host is a loopback address.

    The host is parsed, not searched for: "127.0.0.1" in a query string,
    a password or a longer host name does not make a URL loopback.
    """

    parts = urlsplit(redis_url)
    if parts.scheme not in ("redis", "rediss"):
        raise ValueError("only redis:// or rediss:// URLs are accepted")
    host = parts.hostname
    if not host:
        raise ValueError("the Redis URL has no host")
    if host != "localhost":
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            raise ValueError(f"host {host!r} is not a loopback address") from None
        if not address.is_loopback:
            raise ValueError(f"host {host!r} is not a loopback address")
    return redis_url


class _NamespacedCache:
    """Puts every key under this run's namespace and records it before writing.

    The cache under test is used unchanged (batched MGET and pipelined SETs);
    only the key strings gain a prefix.
    """

    def __init__(self, inner: RedisEmbeddingCache, namespace: str) -> None:
        self.inner = inner
        self.namespace = namespace
        self.written: set[str] = set()

    async def get(self, key: str) -> list[float] | None:
        return await self.inner.get(self.namespace + key)

    async def set(self, key: str, vector: list[float]) -> None:
        full = self.namespace + key
        self.written.add(full)
        await self.inner.set(full, vector)

    async def get_many(self, keys: Sequence[str]) -> list[list[float] | None]:
        return await self.inner.get_many([self.namespace + key for key in keys])

    async def set_many(self, items: Sequence[tuple[str, list[float]]]) -> None:
        namespaced = [(self.namespace + key, vector) for key, vector in items]
        self.written.update(key for key, _vector in namespaced)
        await self.inner.set_many(namespaced)


async def _delete_written(admin: Redis, keys: set[str]) -> None:
    ordered = sorted(keys)
    for start in range(0, len(ordered), _DELETE_CHUNK):
        await admin.delete(*ordered[start : start + _DELETE_CHUNK])


async def run(redis_url: str, *, texts: int, queries: int, dimensions: int) -> dict:
    validate_redis_url(redis_url)
    admin = Redis.from_url(redis_url)
    provider = DeterministicEmbeddingProvider(dimensions=dimensions)
    redis_cache = RedisEmbeddingCache(redis_url, ttl_seconds=KEY_TTL_SECONDS)
    cache = _NamespacedCache(redis_cache, f"odirag-bench:{uuid.uuid4().hex}:")
    version = f"bench-{uuid.uuid4().hex[:8]}"
    try:
        query_provider = CachedQueryEmbeddingProvider(provider, cache, version=version)
        await query_provider.embed_query("社保补贴怎么申请")  # populate
        query_ms = []
        for _ in range(queries):
            started = time.perf_counter()
            await query_provider.embed_query("社保补贴怎么申请")
            query_ms.append((time.perf_counter() - started) * 1000)

        batcher = EmbeddingBatcher(provider, cache, batch_size=32, version=version)
        corpus = [f"第{index}条 政策条款内容示例" for index in range(texts)]
        started = time.perf_counter()
        cold = await batcher.embed(corpus)
        cold_seconds = time.perf_counter() - started
        started = time.perf_counter()
        warm = await batcher.embed(corpus)
        warm_seconds = time.perf_counter() - started
        assert cold.embedded_count == texts and warm.cache_hits == texts
        assert cold.vectors == warm.vectors
    finally:
        try:
            # Exactly the keys this run wrote; never FLUSHDB, never a pattern.
            await _delete_written(admin, cache.written)
        finally:
            await redis_cache.close()
            await admin.aclose()
    ordered = sorted(query_ms)
    return {
        "query_cache_hit_ms": {
            "median": round(statistics.median(ordered), 3),
            "p95": round(ordered[int(0.95 * (len(ordered) - 1))], 3),
            "n": queries,
        },
        "batch_texts": texts,
        "batch_cold_seconds": round(cold_seconds, 3),
        "batch_warm_seconds": round(warm_seconds, 3),
        "dimensions": dimensions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--redis-url", required=True)
    parser.add_argument("--texts", type=int, default=2000)
    parser.add_argument("--queries", type=int, default=500)
    parser.add_argument("--dimensions", type=int, default=1024)
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    try:
        validate_redis_url(args.redis_url)
    except ValueError as exc:
        raise SystemExit(f"refusing this Redis URL: {exc}") from None
    result = asyncio.run(
        run(args.redis_url, texts=args.texts, queries=args.queries, dimensions=args.dimensions)
    )
    print(json.dumps({"label": args.label, **result}, indent=2))


if __name__ == "__main__":
    main()
