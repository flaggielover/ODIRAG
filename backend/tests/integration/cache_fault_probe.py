"""Real loopback cache failures under production budgets, outside the application heap."""

import asyncio
import sys
import time
from contextlib import asynccontextmanager

import pytest

from app.cache import RedisEmbeddingCache
from app.providers import ProviderUnavailableError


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


async def saturation():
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


async def queued(method):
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


async def cancelled():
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


async def stalled(pause_before):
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


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["saturation"]:
            asyncio.run(saturation())
        case ["queued", method]:
            asyncio.run(queued(method))
        case ["cancelled"]:
            asyncio.run(cancelled())
        case ["stalled", pause]:
            asyncio.run(stalled(int(pause)))
        case _:
            raise ValueError("unknown cache scenario")
