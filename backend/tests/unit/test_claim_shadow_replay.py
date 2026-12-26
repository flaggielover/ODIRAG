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
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts" / "eval"))
    return importlib.import_module("claim_shadow_replay")


def _case(replay):
    items, _ = replay.layers._load(*replay.layers.SETS["phenomena_v1"])
    return next(i for i in items if i["item_id"] == "vp1-13-cross_document-one_doc_only")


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
        await replay.replay(replay.Worker(pool), replay.layers._request(_case(replay)), budget_s=5)
    assert len(observed) == 1 and observed[0] != main_thread


async def test_failure_is_recorded_without_raw_exception(replay, monkeypatch):
    def broken(request):
        raise RuntimeError("sensitive-message")

    monkeypatch.setattr(replay.Worker, "_rules", staticmethod(broken))
    with ThreadPoolExecutor(1) as pool:
        row = await replay.replay(replay.Worker(pool), replay.layers._request(_case(replay)))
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


@pytest.mark.parametrize(
    "primary,shadow,covered,supported",
    [
        (False, True, False, False),
        (False, True, False, True),
        (False, True, True, True),
        (True, False, True, True),
    ],
)
def test_coverage_comparison_keeps_both_denominators(replay, primary, shadow, covered, supported):
    row = {
        "primary": primary,
        "shadow": shadow,
        "covered": covered,
        "supported": supported,
    }
    report = replay.coverage_comparison([row])
    decision = shadow and covered
    assert report["blocked"] == int(not covered)
    assert report["blocked_supported"] == int(not covered and supported)
    assert report["blocked_shadow_accepts"] == int(shadow and not covered)
    assert report["false_accepts"] == int(decision and not supported)
    assert report["false_rejects"] == int(not decision and supported)
    assert report["disagreements"] == int(decision != primary)
    assert row["shadow"] is shadow


def test_primary_cannot_bypass_coverage_in_paired_report(replay):
    with pytest.raises(ValueError, match="coverage"):
        replay.coverage_comparison([{"covered": False, "primary": True}])


async def test_known_missing_document_is_visible_before_and_after_coverage(replay):
    report = await replay.run([_case(replay)])
    assert report["paired"] == 1
    assert report["errors"]["primary"]["false_accepts"] == 0
    gated = report["shadow_with_coverage"]
    assert gated["blocked"] == 1 and gated["false_accepts"] == 0
    assert gated["blocked_shadow_accepts"] == report["errors"]["shadow"]["false_accepts"]
    assert not gated["disagreements"]


class CountingPool(ThreadPoolExecutor):
    def __init__(self):
        super().__init__(max_workers=1)
        self.submitted = 0
        self.ready = asyncio.Event()
        self.reject = False

    def submit(self, fn, /, *args, **kwargs):
        if self.reject:
            raise RuntimeError("submission failed")
        self.submitted += 1
        result = super().submit(fn, *args, **kwargs)
        self.ready.set()
        return result


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.parametrize("pending", [False, True])
async def test_only_physical_completion_frees_shadow_slot(replay, monkeypatch, cancel, pending):
    request = replay.layers._request(_case(replay))
    held = threading.Event()
    entered = threading.Event()
    original = replay.Worker._rules

    def block():
        entered.set()
        assert held.wait(5)

    def verify(item):
        if not pending:
            block()
        return original(item)

    monkeypatch.setattr(replay.Worker, "_rules", staticmethod(verify))
    with CountingPool() as pool:
        a, b = replay.Worker(pool), replay.Worker(pool)
        if pending:
            # Separately occupy the executor, leaving the admitted job queued.
            ThreadPoolExecutor.submit(pool, block)
        try:
            first = asyncio.create_task(a.verify(request))
            await asyncio.wait_for(pool.ready.wait(), 2)
            assert await asyncio.to_thread(entered.wait, 2)
            if cancel:
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
            else:
                with pytest.raises(TimeoutError):
                    await asyncio.wait_for(first, 0.01)
            for worker in [a, b] * 3:
                row = await replay.replay(worker, request, budget_s=0.05)
                assert row["shadow"] is None and row["error"]
            assert pool.submitted == 1
            assert row["error"].startswith("ShadowBusy:")
        finally:
            held.set()
        await asyncio.wrap_future(ThreadPoolExecutor.submit(pool, lambda: None))
        recovered = await replay.replay(b, request, budget_s=3)
        assert not recovered["error"] and recovered["shadow"] is not None
        assert pool.submitted == 2


async def test_submit_failure_does_not_consume_capacity(replay):
    request = replay.layers._request(_case(replay))
    with CountingPool() as pool:
        worker = replay.Worker(pool)
        pool.reject = True
        failed = await replay.replay(worker, request, budget_s=3)
        assert failed["error"] and failed["shadow"] is None
        pool.reject = False
        assert not (await replay.replay(worker, request, budget_s=3))["error"]
