"""Embedding cache round trips: batched reads and writes, one Redis client per loop."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar

import pytest

from app.cache import InMemoryEmbeddingCache, RedisEmbeddingCache
from app.cache import embedding as cache_module
from app.embedding import DeterministicEmbeddingProvider
from app.embedding.batcher import EmbeddingBatcher


class CountingBatchCache(InMemoryEmbeddingCache):
    def __init__(self) -> None:
        super().__init__()
        self.get_many_calls: list[int] = []
        self.set_many_calls: list[int] = []
        self.single_calls = 0

    async def get(self, key: str) -> list[float] | None:
        self.single_calls += 1
        return await super().get(key)

    async def set(self, key: str, vector: list[float]) -> None:
        self.single_calls += 1
        await super().set(key, vector)

    async def get_many(self, keys: Sequence[str]) -> list[list[float] | None]:
        self.get_many_calls.append(len(keys))
        return [self.values.get(key) for key in keys]

    async def set_many(self, items: Sequence[tuple[str, list[float]]]) -> None:
        self.set_many_calls.append(len(items))
        for key, vector in items:
            self.values[key] = list(vector)


class PlainCache:
    """A cache implementing only the two-method protocol."""

    def __init__(self) -> None:
        self.values: dict[str, list[float]] = {}

    async def get(self, key: str) -> list[float] | None:
        return self.values.get(key)

    async def set(self, key: str, vector: list[float]) -> None:
        self.values[key] = vector


TEXTS = [f"第{index}条" for index in range(10)]


async def test_batcher_reads_and_writes_one_window_at_a_time() -> None:
    provider = DeterministicEmbeddingProvider(dimensions=8)
    cache = CountingBatchCache()
    batcher = EmbeddingBatcher(provider, cache, batch_size=4)

    cold = await batcher.embed(TEXTS)
    # 10 texts in windows of 4: reads 4+4+2, writes 4+4+2, no per-key calls.
    assert cache.get_many_calls == [4, 4, 2]
    assert cache.set_many_calls == [4, 4, 2]
    assert cache.single_calls == 0
    assert (cold.cache_hits, cold.embedded_count) == (0, 10)
    expected = tuple(tuple(vector) for vector in await provider.embed_documents(TEXTS))
    assert cold.vectors == expected

    warm = await batcher.embed(TEXTS)
    assert cache.get_many_calls == [4, 4, 2, 4, 4, 2]
    assert cache.set_many_calls == [4, 4, 2]
    assert (warm.cache_hits, warm.embedded_count) == (10, 0)
    assert warm.vectors == expected


async def test_batcher_mixes_hits_and_misses_in_input_order() -> None:
    provider = DeterministicEmbeddingProvider(dimensions=8)
    cache = CountingBatchCache()
    batcher = EmbeddingBatcher(provider, cache, batch_size=3)
    await batcher.embed(TEXTS[::2])
    mixed = await batcher.embed(TEXTS)
    assert (mixed.cache_hits, mixed.embedded_count) == (5, 5)
    expected = tuple(tuple(vector) for vector in await provider.embed_documents(TEXTS))
    assert mixed.vectors == expected


async def test_caches_without_batch_methods_still_work() -> None:
    provider = DeterministicEmbeddingProvider(dimensions=8)
    plain = PlainCache()
    batcher = EmbeddingBatcher(provider, plain, batch_size=4)
    first = await batcher.embed(TEXTS)
    second = await batcher.embed(TEXTS)
    assert second.cache_hits == 10 and second.vectors == first.vectors
    assert len(plain.values) == 10


class FakeRedis:
    created: ClassVar[list[FakeRedis]] = []

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.closed = False
        self.store: dict[str, str] = {}
        FakeRedis.created.append(self)

    @classmethod
    def from_url(cls, _url: str, **_kwargs: Any) -> FakeRedis:
        return cls()

    async def get(self, key: str) -> str | None:
        assert asyncio.get_running_loop() is self.loop, "client used from another loop"
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int) -> None:
        assert asyncio.get_running_loop() is self.loop, "client used from another loop"
        self.store[key] = value

    async def aclose(self) -> None:
        self.closed = True


def test_one_redis_client_per_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeRedis.created = []
    monkeypatch.setattr(cache_module, "Redis", FakeRedis)
    cache = RedisEmbeddingCache("redis://unused")

    async def use() -> None:
        await cache.set("k", [1.0, 2.0])
        assert await cache.get("k") == [1.0, 2.0]
        assert await cache.get("missing") is None

    asyncio.run(use())
    assert len(FakeRedis.created) == 1  # three calls, one client

    async def use_and_close() -> None:
        await cache.get("k")
        await cache.close()

    asyncio.run(use_and_close())
    # A new loop gets its own client; close() closes that one.
    assert len(FakeRedis.created) == 2
    assert FakeRedis.created[1].closed and not FakeRedis.created[0].closed


def test_cache_healthy_queue_drains_after_saturation_and_cancel():
    # Unrelated fixtures can stall the parent loop beyond the 125 ms
    # checkout deadline. Keep both real cache budgets and the 2 s guard.
    subprocess.run(
        [sys.executable, "-E", "-m", "tests.unit.test_embedding_cache_batching"],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        timeout=10,
    )


async def _probe_healthy_queue(monkeypatch):
    ready = asyncio.Event()
    release = asyncio.Event()
    in_use = peak = 0

    class Controlled(FakeRedis):
        async def get(self, key):
            nonlocal in_use, peak
            in_use += 1
            peak = max(peak, in_use)
            if in_use == 16:
                ready.set()
            try:
                await release.wait()
                return "[2.5]"
            finally:
                in_use -= 1

    monkeypatch.setattr(cache_module, "Redis", Controlled)
    cache = RedisEmbeddingCache("redis://unused")
    try:
        async with asyncio.timeout(2):
            for _ in range(2):
                ready.clear()
                release.clear()
                active = [asyncio.create_task(cache.get("k")) for _ in range(16)]
                await ready.wait()
                queued = [asyncio.create_task(cache.get("k")) for _ in range(33)]
                await asyncio.sleep(0)
                queued[0].cancel()
                with pytest.raises(asyncio.CancelledError):
                    await queued[0]
                assert in_use == peak == 16
                release.set()
                assert await asyncio.gather(*active, *queued[1:]) == [[2.5]] * 48
                assert in_use == 0
    finally:
        await cache.close()


if __name__ == "__main__":
    with pytest.MonkeyPatch.context() as patch:
        asyncio.run(_probe_healthy_queue(patch))
