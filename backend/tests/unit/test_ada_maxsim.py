"""Exercise the CPU candidate without installing models or a native runtime."""

import asyncio
import importlib
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

from app.rerank import RerankResult


@pytest.fixture
def script(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts/eval"))
    before = sys.path.copy()
    try:
        return importlib.import_module("ada_maxsim")
    finally:
        sys.path[:] = before


class Tokens:
    def __init__(self):
        self.queries = []

    def encode(self, texts):
        self.queries.extend(texts)
        return [], [np.eye(2)]


async def test_full_pool_scored_repeatedly_with_stable_ties(script):
    encoder = Tokens()
    docs = ["first"] * 58 + ["last", "also"]
    pool = script.MaxSim(encoder, docs, [np.array([[1, 0]])] * 58 + [np.eye(2), np.eye(2)])
    for k in [5, 10, 15]:
        hits = await pool.rerank("q", docs, k)
        assert hits == [RerankResult(58, 1), RerankResult(59, 1)] + [
            RerankResult(i, 0.5) for i in range(k - 2)
        ]
    assert encoder.queries == ["q"] * 3
    with pytest.raises(ValueError, match="snapshot"):
        await pool.rerank("q", ["unseen"], 1)
    with pytest.raises(ValueError, match="count"):
        await pool.rerank("q", [*docs, "also"], 5)


def test_invalid_inputs_cannot_change_ranker_or_emit_scores(script, tmp_path):
    path = tmp_path / "model"
    path.write_bytes(b"other version")
    with pytest.raises(ValueError, match="incorrect revision"):
        script.checked(path, script.WEIGHTS)
    for features in [np.empty((0, 2)), np.zeros((1, 2)), np.array([[np.nan, 1]])]:
        with pytest.raises(ValueError, match="invalid token"):
            script.unit(features)
    assert np.allclose(script.unit(np.array([[3.0, 4.0]])), [[0.6, 0.8]])


async def test_double_cancel_waits_for_native_work_and_preserves_next_call(script):
    started = threading.Event()
    finish = threading.Event()
    done = threading.Event()

    def hold():
        started.set()
        finish.wait(5)
        done.set()
        raise ValueError("late result")

    task = asyncio.create_task(script.serial_call(hold))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
    finally:
        finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert done.is_set()
    assert await script.serial_call(len, "ready") == 5


async def test_two_queries_cannot_share_rankings(script):
    class Encoder:
        def encode(self, texts):
            return [], [np.array([[1.0, 0.0]]) if texts == ["a"] else np.array([[0.0, 1.0]])]

    docs = ["a", "b"]
    pool = script.MaxSim(Encoder(), docs, [np.array([[1.0, 0.0]]), np.array([[0.0, 1.0]])])
    result = await asyncio.gather(*(pool.rerank(query, docs, 1) for query in docs))
    assert result == [[RerankResult(0, 1.0)], [RerankResult(1, 1.0)]]
