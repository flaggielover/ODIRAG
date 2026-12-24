"""Bound the optional cache without bypassing retrieval, grounding or evidence."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from contextlib import asynccontextmanager

import pytest
from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.cache import RedisEmbeddingCache
from app.providers import ProviderUnavailableError

from .test_evaluation_reproducibility import _index_documents, _questions


@asynccontextmanager
async def broken_cache(mode, *, commands_ready=None, peer_ready=None):
    commands = 0
    accepted = []

    async def peer(reader, writer):
        nonlocal commands
        accepted.append(writer)
        if peer_ready is not None:
            peer_ready.set()
        try:
            # redis-py serializes connection setup under the pool lock.
            # Acknowledge CLIENT SETINFO so *each* request reaches its
            # command before the fault, even with simultaneous callers.
            if mode != "handshake":
                while True:
                    header = await reader.readline()
                    if not header:
                        return
                    parts = []
                    for _ in range(int(header[1:])):
                        size = int((await reader.readline())[1:])
                        parts.append((await reader.readexactly(size + 2))[:-2])
                    if parts[0].upper() != b"CLIENT":
                        break
                    writer.write(b"+OK\r\n")
                    await writer.drain()
            if commands_ready is not None:
                commands += 1
                if commands == 16:
                    commands_ready.set()
            if mode == "disconnect":
                writer.transport.abort()
            else:
                await reader.read()
        finally:
            writer.close()

    server = await asyncio.start_server(peer, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    if mode == "refused":
        server.close()
    cache = RedisEmbeddingCache(f"redis://127.0.0.1:{port}?max_connections=999&socket_timeout=30")
    try:
        yield cache, accepted
    finally:
        await cache.close()
        server.close()
        await server.wait_closed()
        for writer in accepted:
            writer.close()


@pytest.mark.parametrize("stage", ["handshake", "silent"])
async def test_silent_cache_has_a_deadline(stage):
    peer_ready = asyncio.Event()
    async with broken_cache(stage, peer_ready=peer_ready) as (cache, accepted):
        operations = (
            lambda: cache.get("k"),
            lambda: cache.get_many(["k"]),
            lambda: cache.set("k", [1.0]),
            lambda: cache.set_many([("k", [1.0])]),
        )
        for expected, operation in enumerate(operations, 1):
            peer_ready.clear()
            # Client expiry can run before the peer callback for that socket.
            # Require both observations within the original per-call limit.
            async with asyncio.timeout(1.5):
                with pytest.raises(ProviderUnavailableError):
                    await operation()
                await peer_ready.wait()
            assert len(accepted) == expected
        assert len(accepted) == 4


async def test_saturation_never_opens_more_than_pool_budget():
    async with broken_cache("silent") as (cache, accepted):
        pool = cache._client().connection_pool
        warm = [await pool.get_connection() for _ in range(16)]
        for connection in warm:
            await pool.release(connection)
        async with asyncio.timeout(2):
            outcomes = await asyncio.gather(
                *(cache.get(str(i)) for i in range(48)), return_exceptions=True
            )
        assert all(isinstance(exc, ProviderUnavailableError) for exc in outcomes)
        assert len(accepted) == 16
        assert not cache._client().connection_pool._in_use_connections


@pytest.mark.parametrize("mode", ["refused", "silent", "disconnect"])
async def test_chat_with_cache_failure(app, client, auth_headers, monkeypatch, mode):
    docs = await _index_documents(app, client, auth_headers)
    questions = _questions(docs)
    provider = app.state.runtime.query_embedding_provider
    calls = []
    original = provider.provider.embed_query

    async def calculate(text):
        calls.append(text)
        return await original(text)

    monkeypatch.setattr(provider.provider, "embed_query", calculate)
    async with broken_cache(mode) as (cache, accepted):
        monkeypatch.setattr(provider, "cache", cache)

        async def ask(question):
            response = await client.post(
                "/api/chat", headers=auth_headers, json={"query": question["question"]}
            )
            assert response.status_code == 200
            return response.json()

        async with asyncio.timeout(5):
            good, bad = await asyncio.gather(*(ask(q) for q in questions))
        assert len(calls) == 2
        if mode != "refused":
            assert len(accepted) == 2
        assert not good["refusal"]
        assert good["evidence_sufficiency"]["sufficient"]
        assert docs[0][0] in {c["document_id"] for c in good["citations"]}
        assert "research funding" in good["answer"]
        assert bad["refusal"] and not bad["citations"]
        assert not bad["evidence_sufficiency"]["sufficient"]


@pytest.mark.skipif(not os.getenv("ODIRAG_TEST_REDIS_URL"), reason="requires disposable Redis")
async def test_real_redis_recovers_after_connection_loss(app, client, auth_headers, monkeypatch):
    docs = await _index_documents(app, client, auth_headers)
    url = os.environ["ODIRAG_TEST_REDIS_URL"]
    cache = RedisEmbeddingCache(url)
    admin = Redis.from_url(url)
    provider = app.state.runtime.query_embedding_provider
    monkeypatch.setattr(provider, "cache", cache)
    monkeypatch.setattr(provider, "version", uuid.uuid4().hex)
    calls = []
    original = provider.provider.embed_query

    async def calculate(text):
        calls.append(text)
        return await original(text)

    monkeypatch.setattr(provider.provider, "embed_query", calculate)
    question = _questions(docs)[0]["question"]
    try:

        async def ask():
            response = await client.post(
                "/api/chat", headers=auth_headers, json={"query": question}
            )
            assert response.status_code == 200
            return response.json()["citations"]

        citations = await ask()
        assert citations and len(calls) == 1
        identity = await cache._client().client_id()
        assert await admin.client_kill_filter(_id=identity) == 1
        assert await ask() == citations
        assert await ask() == citations
        assert len(calls) == 1
    finally:
        await cache.close()
        for item in calls:
            await admin.delete(provider._key(item))
        await admin.aclose()


@pytest.mark.skipif(not os.getenv("ODIRAG_TEST_REDIS_URL"), reason="requires disposable Redis")
async def test_healthy_cache_burst_waits_within_existing_deadline():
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


@pytest.mark.parametrize("method", ["get", "get_many", "set", "set_many"])
async def test_queued_burst_does_not_reconnect_after_inflight_failure(method):
    # The first 16 requests are already in I/O. The remaining requests start
    # before the first socket fails but their checkout deadlines expire later.
    ready = asyncio.Event()
    async with broken_cache("silent", commands_ready=ready) as (cache, accepted):
        pool = cache._client().connection_pool
        warm = [await pool.get_connection() for _ in range(16)]
        for connection in warm:
            await pool.release(connection)
        args = {
            "get": ("k",),
            "get_many": (["k"],),
            "set": ("k", [1.0]),
            "set_many": ([("k", [1.0])],),
        }

        async def request():
            with pytest.raises(ProviderUnavailableError):
                await getattr(cache, method)(*args[method])

        async with asyncio.timeout(2):
            active = [asyncio.create_task(request()) for _ in range(16)]
            await ready.wait()
            assert len(pool._in_use_connections) == 16
            waiting = [asyncio.create_task(request()) for _ in range(32)]
            await asyncio.sleep(0)
            # Fail existing I/O while new calls are waiting for a slot.
            for writer in accepted[:16]:
                writer.transport.abort()
            await asyncio.gather(*active, *waiting)
        assert len(accepted) == 16
        assert not pool._in_use_connections
        await request()
        assert len(accepted) == 17
        assert not pool._in_use_connections


async def test_cache_cancellation_releases_waiters_and_allows_new_io():
    ready = asyncio.Event()
    async with broken_cache("silent", commands_ready=ready) as (cache, accepted):
        pool = cache._client().connection_pool
        async with asyncio.timeout(2):
            active = [asyncio.create_task(cache.get("k")) for _ in range(16)]
            await ready.wait()
            assert len(accepted) == len(pool._in_use_connections) == 16
            waiting = asyncio.create_task(cache.get("k"))
            await asyncio.sleep(0)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            for task in active:
                task.cancel()
            for task in active:
                with pytest.raises(asyncio.CancelledError):
                    await task
            assert not pool._in_use_connections
            assert not cache._loop_client()._slots.locked()
            with pytest.raises(ProviderUnavailableError):
                await cache.get("k")
            assert len(accepted) == 17


@pytest.mark.skipif(not os.getenv("ODIRAG_TEST_REDIS_URL"), reason="requires disposable Redis")
@pytest.mark.parametrize("failure", ["wrongtype", "oom", "cancel"])
def test_queued_cache_hits_survive_unrelated_request_failure(failure):
    import subprocess
    import sys
    from pathlib import Path

    # A full collection of unrelated application fixtures can exceed the
    # entire cache deadline. Keep real Redis I/O and both production budgets.
    subprocess.run(
        [sys.executable, "-m", "tests.integration.cache_queue_probe", failure],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        timeout=10,
    )


@pytest.mark.parametrize("pause_before", [6, 11, 17, 31])
async def test_stalled_burst_does_not_reconnect_after_deadline(pause_before):
    async with broken_cache("silent") as (cache, accepted):
        pool = cache._client().connection_pool
        warm = [await pool.get_connection() for _ in range(16)]
        for connection in warm:
            await pool.release(connection)

        async def read(number):
            with pytest.raises(ProviderUnavailableError):
                await cache.get(str(number))

        async with asyncio.timeout(2):
            loop = asyncio.get_running_loop()
            reads = []
            for number in range(1, 49):
                if number == pause_before:
                    # Inject a blocked loop between starts. Late waiters still have
                    # checkout time when the earlier calls hit their I/O deadline.
                    loop.call_soon(time.sleep, 0.2)
                reads.append(asyncio.create_task(read(number)))
            await asyncio.gather(*reads)
        assert len(accepted) == 16
        assert not pool._in_use_connections


@pytest.mark.parametrize("error", [OSError, RedisTimeoutError])
async def test_io_fault_invalidates_waiter_but_not_next_probe(monkeypatch, error):
    cache = RedisEmbeddingCache("redis://127.0.0.1:1")
    entered, fail, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def get(key):
        calls.append(key)
        if len(calls) == 16:
            entered.set()
        if key == "0":
            await fail.wait()
            raise error("injected I/O fault")
        if key != "queued":
            await finish.wait()
        return "[1.0]"

    monkeypatch.setattr(cache._client(), "get", get)
    try:
        async with asyncio.timeout(2):
            active = [asyncio.create_task(cache.get(str(n))) for n in range(16)]
            await entered.wait()
            queued = asyncio.create_task(cache.get("queued"))
            await asyncio.sleep(0)
            fail.set()
            with pytest.raises(ProviderUnavailableError) as cause:
                await active[0]
            assert isinstance(cause.value.__cause__, error)
            with pytest.raises(ProviderUnavailableError) as blocked:
                await queued
            assert isinstance(blocked.value.__cause__, ConnectionError)
            assert "queued" not in calls
            finish.set()
            assert await asyncio.gather(*active[1:]) == [[1.0]] * 15
            assert await cache.get("probe") == [1.0]
    finally:
        finish.set()
        await asyncio.gather(*active, return_exceptions=True)
        await cache.close()
