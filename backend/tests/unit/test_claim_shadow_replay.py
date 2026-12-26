"""No live models, private corpora or production runtime."""

import asyncio
import importlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest


@pytest.fixture
def replay(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "scripts" / "eval")
    )
    return importlib.import_module("claim_shadow_replay")


def _case(replay):
    items, _ = replay.layers._load(*replay.layers.SETS["phenomena_v1"])
    return next(
        i for i in items if i["item_id"] == "vp1-13-cross_document-one_doc_only"
    )


async def test_preserves_primary_on_known_cross_document_disagreement(replay):
    item = _case(replay)
    request = replay.layers._request(item)
    assert not item["supported"]
    with ThreadPoolExecutor(1) as pool:
        result = await replay.replay(replay.Worker(pool), request, budget_s=5)
    # Historical discrepancy indicator, never a correctness target for the shadow.
    assert not result["primary"]
    assert result["shadow"] is not None and not result["error"]
    assert item["answer"] not in json.dumps(result)


async def test_no_shadow_execution_for_oversized_input(replay):
    request = replay.VerificationInput("Q", "文" * 24001, ())
    with ThreadPoolExecutor(1) as pool:
        result = await replay.replay(replay.Worker(pool), request)
    assert result["error"] == "input_too_large" and result["shadow"] is None


async def test_worker_off_loop(replay, monkeypatch):
    main_thread = threading.get_ident()
    observed = []
    original = replay.Worker._rules

    def observe(request):
        observed.append(threading.get_ident())
        return original(request)

    monkeypatch.setattr(replay.Worker, "_rules", staticmethod(observe))
    with ThreadPoolExecutor(1) as pool:
        await replay.replay(
            replay.Worker(pool), replay.layers._request(_case(replay)), budget_s=5
        )
    assert len(observed) == 1 and observed[0] != main_thread


async def test_failure_is_recorded_without_raw_exception(replay, monkeypatch):
    def broken(request):
        raise RuntimeError("sensitive-message")

    monkeypatch.setattr(replay.Worker, "_rules", staticmethod(broken))
    with ThreadPoolExecutor(1) as pool:
        row = await replay.replay(
            replay.Worker(pool), replay.layers._request(_case(replay))
        )
    assert row["error"] and row["shadow"] is None
    assert "sensitive-message" not in json.dumps(row)


async def test_timeout_and_external_cancellation(replay):
    started = asyncio.Event()

    class Stall:
        async def verify(self, request):
            started.set()
            await asyncio.Event().wait()

    request = replay.layers._request(_case(replay))
    result = await replay.replay(Stall(), request, budget_s=0.01)
    assert result["error"] and result["shadow"] is None
    started.clear()
    task = asyncio.create_task(replay.replay(Stall(), request, budget_s=5))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_meter_has_no_provider_and_simulates_at_most_two_calls(replay):
    items, _ = replay.layers._load(*replay.layers.SETS["dev_v2"])
    samples = [await replay.projected(replay.layers._request(item)) for item in items]
    assert any(row["simulated_calls"] for row in samples)
    for row in samples:
        assert row["simulated_calls"] <= 2
        assert row["prompt_chars"] <= 6000 * row["simulated_calls"]
        assert row["max_output_tokens"] == 300 * row["simulated_calls"]
        assert row["judge_errors"] == 0
