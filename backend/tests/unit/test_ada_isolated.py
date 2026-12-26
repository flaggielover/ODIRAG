"""Offline ADA must not start a detached version probe per vector query."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from importlib.metadata import version
from pathlib import Path
from types import ModuleType

import pytest


def _load() -> ModuleType:
    path = Path(__file__).parents[3] / "scripts/eval/ada_isolated.py"
    spec = importlib.util.spec_from_file_location("ada_isolated", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    before = sys.path.copy()
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = before
    return module


script = _load()


class Endpoint:
    def __init__(self) -> None:
        self.reply: object = version("qdrant-client")
        self.methods: list[bytes] = []
        self.connections: set[asyncio.StreamWriter] = set()
        self.pending = asyncio.Event()
        self.idle = asyncio.Event()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections.add(writer)
        self.idle.clear()
        try:
            method = (await reader.readuntil(b"\r\n\r\n")).split()[0]
            self.methods.append(method)
            if method == b"GET" and self.reply is not None:
                body = json.dumps({"version": self.reply}).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
                await writer.drain()
            else:
                self.pending.set()
                await reader.read()
        finally:
            writer.close()
            self.connections.remove(writer)
            if not self.connections:
                self.idle.set()


@pytest.mark.parametrize("invalid", ["0.1.0", "", "broken", 1, None])
async def test_preflight_failure_blocks_writes_and_invalidates_old_check(invalid):
    endpoint = Endpoint()
    async with await asyncio.start_server(endpoint.handle, "127.0.0.1", 0) as server:
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        store = script.IsolatedStore(url=url, collection_name="test")
        with pytest.raises(RuntimeError):
            store._client()
        await store.verify_server()
        endpoint.reply = invalid
        with pytest.raises(TimeoutError if invalid is None else ValueError):
            await store.verify_server()
        with pytest.raises(RuntimeError):
            await store.ensure_collection(32)
        await asyncio.wait_for(endpoint.idle.wait(), 1)
        assert endpoint.methods == [b"GET", b"GET"]
        assert not endpoint.connections


async def _cancel_pending(store, endpoint):
    # A connect failure must fail the test with its original error, even if
    # the endpoint never sees a request. Drain the query on every exit.
    endpoint.pending.clear()
    async with asyncio.TaskGroup() as group:
        task = group.create_task(store.search([1.0], 1))
        await asyncio.wait_for(endpoint.pending.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    await asyncio.wait_for(endpoint.idle.wait(), 1)


async def test_connect_failure_before_first_byte_surfaces_original_error():
    failure = ConnectionRefusedError("probe endpoint unavailable")

    class Refused:
        async def search(self, vector, top_k):
            raise failure

    with pytest.raises(ExceptionGroup) as caught:
        await _cancel_pending(Refused(), Endpoint())
    assert caught.value.exceptions == (failure,)


async def test_single_probe_and_no_extra_connection_after_cancel():
    endpoint = Endpoint()
    async with await asyncio.start_server(endpoint.handle, "127.0.0.1", 0) as server:
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        store = script.IsolatedStore(url=url, collection_name="test")
        await store.verify_server()
        for _ in range(3):
            await _cancel_pending(store, endpoint)
        assert endpoint.methods == [b"GET", b"POST", b"POST", b"POST"]
        assert not endpoint.connections
        store.url = url + "/different"
        with pytest.raises(RuntimeError):
            store._client()


async def test_main_checks_before_setup(monkeypatch):
    class BadVersion(Exception):
        pass

    async def fail(self):
        raise BadVersion

    async def unexpected(*args, **kwargs):
        pytest.fail("collection access before version check")

    monkeypatch.setattr(script.IsolatedStore, "verify_server", fail)
    monkeypatch.setattr(script.QdrantVectorStore, "ensure_collection", unexpected)
    with pytest.raises(BadVersion):
        await script.main()


async def test_query_clients_do_not_start_background_checks(monkeypatch):
    endpoint = Endpoint()
    async with await asyncio.start_server(endpoint.handle, "127.0.0.1", 0) as server:
        url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        store = script.IsolatedStore(url=url, collection_name="test")
        await store.verify_server()
        calls = []
        monkeypatch.setattr(script, "AsyncQdrantClient", lambda **options: calls.append(options))
        store._client()
        assert calls == [{"url": url, "check_compatibility": False, "trust_env": False}]
