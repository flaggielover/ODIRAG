"""Final stabilization P1-04: the Redis cache benchmark must not touch keys it did not write.

scripts/perf/embedding_cache_roundtrips.py ran FLUSHDB before and after the
measurement, guarded only by a substring test on the URL ("127.0.0.1" or
"localhost" anywhere in it). A loopback Redis is often the one a developer
or a small deployment actually uses, and the substring test also accepted
URLs whose host is not loopback at all.

The Redis tests run against a real server and are skipped unless
ODIRAG_TEST_REDIS_URL points at a disposable one (the PostgreSQL integration
workflow provides it). They write their own sentinel keys first and remove
them afterwards; nothing else in the database is touched.
"""

from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from redis.asyncio import Redis

REDIS_URL = os.environ.get("ODIRAG_TEST_REDIS_URL")
_needs_redis = pytest.mark.skipif(not REDIS_URL, reason="ODIRAG_TEST_REDIS_URL is not set")


def _script() -> ModuleType:
    path = (
        Path(__file__).resolve().parents[3] / "scripts" / "perf" / "embedding_cache_roundtrips.py"
    )
    spec = importlib.util.spec_from_file_location("embedding_cache_roundtrips", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "url",
    [
        "redis://127.0.0.1:6379/15",
        "redis://localhost/0",
        "redis://[::1]:6379/2",
        "rediss://127.0.0.1:6380/1",
        "redis://127.0.0.2:6379/0",  # all of 127.0.0.0/8 is loopback
    ],
)
def test_loopback_urls_are_accepted(url: str) -> None:
    assert _script().validate_redis_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        # Each of these contained "127.0.0.1" or "localhost" and passed the
        # old substring check, but the host is not loopback.
        "redis://cache.prod.example:6379/0?note=127.0.0.1",
        "redis://localhost.prod.example:6379/0",
        "redis://127.0.0.1.prod.example:6379/0",
        "redis://admin:127.0.0.1@cache.prod.example:6379/0",
        "redis://10.0.0.5:6379/0#localhost",
        # Not a TCP Redis URL with a host.
        "redis:///0",
        "unix:///var/run/redis.sock?db=0&host=localhost",
        "http://127.0.0.1:6379/0",
        "redis://0.0.0.0:6379/0",
    ],
)
def test_non_loopback_or_malformed_urls_are_refused(url: str) -> None:
    with pytest.raises(ValueError):
        _script().validate_redis_url(url)


async def _snapshot(admin: Redis) -> dict[str, Any]:
    keys = sorted([key async for key in admin.scan_iter(count=1000)])
    return {key: (await admin.type(key), await admin.dump(key)) for key in keys}


async def _plant_sentinels(admin: Redis) -> list[str]:
    tag = uuid.uuid4().hex
    keys = [f"odirag-sentinel:{tag}:string", f"odirag-sentinel:{tag}:hash"]
    await admin.set(keys[0], "keep me")
    await admin.hset(keys[1], mapping={"a": "1", "b": "2"})
    # Shaped exactly like a real cache entry of another deployment.
    keys.append(f"embedding:deterministic:deterministic-local:v1:{tag}")
    await admin.set(keys[2], "[0.25, 0.5]")
    return keys


@_needs_redis
async def test_benchmark_leaves_every_key_it_did_not_write() -> None:
    assert REDIS_URL is not None
    admin = Redis.from_url(REDIS_URL, decode_responses=True)
    sentinels = await _plant_sentinels(admin)
    try:
        before = await _snapshot(admin)
        result = await _script().run(REDIS_URL, texts=64, queries=5, dimensions=8)
        assert result["batch_texts"] == 64
        # Unchanged byte for byte, and the benchmark's own keys are gone.
        assert await _snapshot(admin) == before
    finally:
        await admin.delete(*sentinels)
        await admin.aclose()


@_needs_redis
async def test_benchmark_cleans_up_only_its_own_keys_when_it_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert REDIS_URL is not None
    script = _script()
    original_embed = script.EmbeddingBatcher.embed
    calls = 0

    async def fail_on_the_warm_pass(self, texts):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 2:  # the cold pass has written every key by now
            raise RuntimeError("benchmark interrupted")
        return await original_embed(self, texts)

    monkeypatch.setattr(script.EmbeddingBatcher, "embed", fail_on_the_warm_pass)
    admin = Redis.from_url(REDIS_URL, decode_responses=True)
    sentinels = await _plant_sentinels(admin)
    try:
        before = await _snapshot(admin)
        with pytest.raises(RuntimeError, match="benchmark interrupted"):
            await script.run(REDIS_URL, texts=64, queries=5, dimensions=8)
        assert calls == 2
        assert await _snapshot(admin) == before
    finally:
        await admin.delete(*sentinels)
        await admin.aclose()
