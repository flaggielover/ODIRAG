"""No live connection is required for the offline transport boundaries."""

import asyncio
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts/eval"))
    before = sys.path.copy()
    try:
        module = importlib.import_module("ada_transport")
    finally:
        sys.path[:] = before
    name = "isolated_" + "1" * 32
    writer = module.SerialStore(url=module._LOCAL, collection_name=name)
    writer._verified_url = writer.url

    async def verified(self):
        self._verified_url = self.url

    monkeypatch.setattr(module.SerialStore, "verify_server", verified)
    client = AsyncMock()
    client.get_collections.return_value = SimpleNamespace(collections=[SimpleNamespace(name=name)])
    monkeypatch.setattr(module, "AsyncQdrantClient", Mock(return_value=client))
    return module, writer, client


async def test_no_network_when_disabled_or_missing_reuse(transport):
    module, writer, _ = transport
    async with module.query_store(writer, False) as reader:
        assert reader is writer
    with pytest.raises(ValueError, match="--reuse"):
        await importlib.import_module("ada_maxsim").run(None, grpc_read=True)
    module.AsyncQdrantClient.assert_not_called()


@pytest.mark.parametrize(
    "attr,value",
    [
        ("url", "http://127.0.0.1:16335"),
        ("_verified_url", None),
        ("api_key", "example"),
        ("collection_name", "other"),
        ("closed", True),
        ("busy", True),
    ],
)
async def test_invalid_writer_never_connects(transport, attr, value):
    module, writer, _ = transport
    setattr(writer, attr, value)
    with pytest.raises(ValueError, match="verified"):
        async with module.query_store(writer, True):
            pytest.fail("unexpected access")
    module.AsyncQdrantClient.assert_not_called()


@pytest.mark.parametrize("case", ["empty", "other", "extra", "unavailable"])
async def test_instance_mismatch_closes_reader(transport, case):
    module, writer, client = transport
    entries = client.get_collections.return_value.collections
    if case == "empty":
        entries.clear()
    elif case == "other":
        entries[0].name = "unrelated"
    elif case == "extra":
        entries.append(SimpleNamespace(name="unrelated"))
    else:
        client.get_collections.side_effect = ConnectionRefusedError()
    error = ConnectionRefusedError if case == "unavailable" else ValueError
    with pytest.raises(error):
        async with module.query_store(writer, True):
            pytest.fail("unverified collection")
    client.query_points.assert_not_awaited()
    client.close.assert_awaited_once()


async def test_cancelled_query_cannot_write_or_escape_scope(transport):
    module, writer, client = transport
    started = asyncio.Event()

    async def pause(**kw):
        started.set()
        await asyncio.Event().wait()

    client.query_points.side_effect = pause
    async with module.query_store(writer, True) as reader:
        assert reader is not writer
        opts = module.AsyncQdrantClient.call_args.kwargs
        assert opts["grpc_port"] == 16336 and opts["prefer_grpc"]
        assert opts["grpc_options"]["grpc.enable_http_proxy"] == 0 and not opts["trust_env"]
        lease = reader._client()
        with pytest.raises(AttributeError):
            await lease.upsert()
        with pytest.raises(ValueError, match="target"):
            await lease.query_points(collection_name="other")
        await lease.close()
        task = asyncio.create_task(reader.search([1.0], 1))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert reader.borrows == reader.returns == 2
    assert reader.closed and not writer.closed
    client.upsert.assert_not_awaited()
    client.close.assert_awaited_once()
