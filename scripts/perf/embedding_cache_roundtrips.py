"""Offline benchmark of the Redis embedding cache paths.

Measures, against a real Redis server (``--redis-url``, loopback only):

* query path: CachedQueryEmbeddingProvider.embed_query on a warm cache key
  (one cache read per call, as on every chat request);
* indexing path: EmbeddingBatcher.embed over N texts, cold (all misses:
  N reads + N writes) and warm (N reads).

The embedding provider is the deterministic local one, so the numbers are
cache round-trip cost only, on this machine's loopback network; a remote
Redis adds its network round trip to every call. Usage:

    python scripts/perf/embedding_cache_roundtrips.py --redis-url redis://127.0.0.1:56379/15
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from redis.asyncio import Redis

from app.cache import RedisEmbeddingCache
from app.embedding import CachedQueryEmbeddingProvider, DeterministicEmbeddingProvider
from app.embedding.batcher import EmbeddingBatcher


async def run(redis_url: str, *, texts: int, queries: int, dimensions: int) -> dict:
    admin = Redis.from_url(redis_url)
    await admin.flushdb()
    provider = DeterministicEmbeddingProvider(dimensions=dimensions)
    cache = RedisEmbeddingCache(redis_url)
    version = f"bench-{uuid.uuid4().hex[:8]}"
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
    close = getattr(cache, "close", None)
    if close is not None:
        await close()
    await admin.flushdb()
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
    if "127.0.0.1" not in args.redis_url and "localhost" not in args.redis_url:
        raise SystemExit("refusing a non-loopback Redis: this benchmark flushes the database")
    result = asyncio.run(
        run(args.redis_url, texts=args.texts, queries=args.queries, dimensions=args.dimensions)
    )
    print(json.dumps({"label": args.label, **result}, indent=2))


if __name__ == "__main__":
    main()
