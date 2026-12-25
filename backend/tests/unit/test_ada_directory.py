"""Offline identity and resource checks. No models, cache or Qdrant required."""

import asyncio
import importlib
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import numpy as np
import pytest

from app.rerank import RerankResult


@pytest.fixture
def directory(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts/eval"))
    before = sys.path.copy()
    try:
        return importlib.import_module("ada_directory")
    finally:
        sys.path[:] = before


def test_identifier_must_be_unique_on_both_sides(directory):
    rows = [
        "甲办〔2020〕1号",
        "乙办〔2020〕1号",
        "乙办〔2020〕1号",
        None,
        None,
        "丙厅〔2020〕1号",
        None,
    ]
    assert directory.unique_numbers(
        ["a", "b", "c", "d", "d", "e", "e"], [{"document_number": n} for n in rows]
    ) == {"a": rows[0]}
    with pytest.raises(ValueError):
        directory.unique_numbers(["a"], [])


async def test_multiple_identifiers_keep_full_pool_scores(directory):
    script = importlib.import_module("ada_maxsim")

    class Encoder:
        def encode(self, texts):
            return [], [np.array([[1.0, 0.0]])]

    docs = ["a", "b", "c"]
    pool = script.MaxSim(
        Encoder(), docs, [np.array([[s, 0.0]]) for s in (0.9, 0.8, 0.7)]
    )
    query = "甲办〔２０２４〕 53号和乙局〔2025〕13号"
    baseline = await pool.rerank(query, docs, 3)
    pool.numbers = {"b": "乙局〔2025〕13号", "c": "甲办〔2024〕53号"}
    assert await pool.rerank(query, docs, 2) == baseline[1:]
    for q in ("甲办〔2024〕530号", "甲厅〔2024〕53号", "乙局〔2026〕13号", "53号"):
        assert await pool.rerank(q, docs, 3) == baseline
    assert await pool.rerank(query, docs[:1], 1) == [RerankResult(0, 0.9)]


async def test_only_verified_serial_leases_return_and_close(monkeypatch, directory):
    url = "http://127.0.0.1:16334"
    store = directory.SerialStore(url=url, collection_name="isolated")
    client = AsyncMock()
    monkeypatch.setattr(directory.IsolatedStore, "_client", lambda _: client)
    with pytest.raises(RuntimeError):
        store._client()
    store._verified_url = url
    lease = store._client()
    with pytest.raises(RuntimeError):
        store._client()
    await lease.close()
    with pytest.raises(RuntimeError):
        await lease.close()
    with pytest.raises(RuntimeError):
        await lease.count()
    store.url = "http://127.0.0.1:16335"
    with pytest.raises(RuntimeError):
        store._client()
    store.url = url
    await store._client().close()
    assert store.borrows == store.returns == 2
    await store.aclose()
    await store.aclose()
    client.close.assert_awaited_once()
    with pytest.raises(RuntimeError):
        store._client()


async def test_cancel_query_and_drain_client(monkeypatch, directory):
    url = "http://127.0.0.1:16334"
    store = directory.SerialStore(url=url, collection_name="isolated")
    store._verified_url = url
    client = AsyncMock()
    monkeypatch.setattr(directory.IsolatedStore, "_client", lambda _: client)
    entered = asyncio.Event()
    done = asyncio.Event()

    async def blocked(**kwargs):
        entered.set()
        await done.wait()

    client.query_points.side_effect = blocked
    task = asyncio.create_task(store.search([0.1], 1))
    await asyncio.wait_for(entered.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert store.borrows == store.returns == 1
    entered.clear()
    client.close.side_effect = blocked
    closing = asyncio.create_task(store.aclose())
    await asyncio.wait_for(entered.wait(), 5)
    closing.cancel()
    await asyncio.sleep(0)
    closing.cancel()
    done.set()
    with pytest.raises(asyncio.CancelledError):
        await closing
    client.close.assert_awaited_once()


def test_issuer_suffix_is_not_a_second_reference(directory):
    ids = {"a": "财办〔2024〕5号", "b": "海财办〔2024〕5号"}
    hits = [RerankResult(0, 0.9), RerankResult(1, 0.8)]
    assert directory.promote("海财办〔2024〕5号", ["a", "b"], hits, ids) == hits[::-1]
    assert (
        directory.promote("海财办〔2024〕5号和财办〔2024〕5号", ["a", "b"], hits, ids)
        == hits
    )
