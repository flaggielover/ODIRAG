"""No live models, private corpora or production runtime."""

import asyncio
import gc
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


def _two_sources(replay):
    items, _ = replay.layers._load(*replay.layers.SETS["dev_v2"])
    return next(i for i in items if i["item_id"] == "vc2-d21-unsupported_addition")


async def _fixture_cli(replay, monkeypatch, capsys, items):
    monkeypatch.setattr(replay.layers, "SETS", {"fixture": ("fixed", "0" * 64)})
    monkeypatch.setattr(replay.layers, "_load", lambda *args: (items, "0" * 64))
    # Release prior test cycles before the CLI starts. The real worker clock,
    # including collections during the request, still has exactly 150 ms.
    gc.collect()
    status = await replay.main()
    out = capsys.readouterr()
    assert not out.err
    assert items[0]["item_id"] not in out.out and "secret-marker" not in out.out
    return status, json.loads(out.out)


@pytest.mark.parametrize("fault", ["judge_error", "judge_timeout", "exhausted"])
async def test_complete_shadow_does_not_clear_simulation_fault(replay, monkeypatch, capsys, fault):
    from app.rag.verification.base import ClaimVerdictLabel
    from app.rag.verification.llm_judge import JudgeVerdict

    row = _two_sources(replay)
    if fault == "judge_error":

        async def fail(self, **kwargs):
            raise ValueError("secret-marker")

        monkeypatch.setattr(replay.Meter, "complete", fail)
    elif fault == "judge_timeout":

        async def timeout(*args, **kwargs):
            return JudgeVerdict(ClaimVerdictLabel.NOT_SUPPORTED, "judge_timeout", "secret-marker")

        monkeypatch.setattr(replay.HybridClaimVerifier, "_ask", timeout)
    else:
        row["answer"] *= 3
    status, report = await _fixture_cli(replay, monkeypatch, capsys, [row])
    assert status == 1
    result = report["sets"]["fixture"]
    assert result["requests"] == result["paired"] == 1
    ledger = result["simulation_only"]
    if fault == "exhausted":
        assert ledger["budget_exhausted"] == 1 and ledger["simulated_calls"] == 2
    else:
        assert ledger["judge_errors"] == 1


@pytest.mark.parametrize(
    "fault",
    ["swapped", "replacement", "extra", "missing", "output", "wrong_system", "wrong_counter"],
)
async def test_meter_detects_drift_even_when_totals_are_preserved(
    replay, monkeypatch, capsys, fault
):
    row = _two_sources(replay)
    original = replay.Meter.complete

    async def change(self, *, system, user, max_tokens):
        if fault == "swapped":
            lines = user.splitlines()
            a, b = lines.index(next(s for s in lines if s.startswith("[1] "))), lines.index(
                next(s for s in lines if s.startswith("[2] "))
            )
            lines[a], lines[b] = lines[b], lines[a]
            user = "\n".join(lines)
        elif fault == "replacement":
            title = row["evidence_list"][1]["title"]
            user = user.replace(title, "乙" * len(title))
        elif fault == "extra":
            await original(self, system=system, user=user, max_tokens=max_tokens)
        elif fault == "missing":
            return '{"label":"not_supported"}'
        elif fault == "output":
            max_tokens += 1
        elif fault == "wrong_counter":
            self.chars -= 1
        else:
            system = "乙" + system[1:]
        return await original(self, system=system, user=user, max_tokens=max_tokens)

    monkeypatch.setattr(replay.Meter, "complete", change)
    status, report = await _fixture_cli(replay, monkeypatch, capsys, [row])
    assert status == 1
    record = report["sets"]["fixture"]
    assert record["paired"] == 1 and record["simulation_only"]["dispatch_mismatches"] == 1
    if fault in ("replacement", "swapped", "wrong_system"):
        assert record["simulation_only"]["prompt_chars"] == 390


@pytest.mark.parametrize(
    "fault",
    [
        "duplicate_id",
        "no_evidence",
        "blank_evidence",
        "wrong_label",
        "null_evidence",
        "mislabeled",
        "wrong_type",
    ],
)
async def test_invalid_input_stops_before_any_work(replay, monkeypatch, capsys, fault):
    row = _two_sources(replay)
    items = [row]
    if fault == "duplicate_id":
        items.append(dict(row))
    elif fault == "no_evidence":
        row["evidence_list"] = []
    elif fault == "null_evidence":
        row["evidence_list"] = None
    elif fault == "mislabeled":
        row["supported"] = not row["supported"]
    elif fault == "wrong_type":
        row["evidence_list"][0]["content"] = True
    elif fault == "blank_evidence":
        row["evidence_list"][1]["content"] = " "
    else:
        row["supported"] = 0

    async def never(*args, **kwargs):
        pytest.fail("admitted invalid input")

    monkeypatch.setattr(replay, "replay", never)
    status, report = await _fixture_cli(replay, monkeypatch, capsys, items)
    assert (
        status == 2 and report["error"] == "invalid_fixture" and not report["execution_authorized"]
    )


async def test_same_snapshot_for_both_passes(replay, monkeypatch, capsys):
    row = _two_sources(replay)
    original = replay.replay
    dispatched = []

    async def rotate(worker, request):
        dispatched.append(request)
        result = await original(worker, request)
        row["evidence_list"].clear()
        row["answer"] = "secret-marker"
        return result

    project = replay.projected

    async def traced(request):
        assert request is dispatched[0]
        return await project(request)

    monkeypatch.setattr(replay, "replay", rotate)
    monkeypatch.setattr(replay, "projected", traced)
    status, report = await _fixture_cli(replay, monkeypatch, capsys, [row])
    assert status == 0 and not report["execution_authorized"]
    assert report["sets"]["fixture"]["simulation_only"]["simulated_calls"] == 1


@pytest.mark.parametrize(
    "fault",
    [
        "two",
        "wrong_primary",
        "invalid_bit",
        "reversed_agreement",
        "wrong_worker",
        "empty_observation",
    ],
)
async def test_rejects_inconsistent_shadow_observations(replay, monkeypatch, capsys, fault):
    row = _two_sources(replay)
    original = replay.run_shadow_verifiers

    async def malformed(*args, **kwargs):
        payload = await original(*args, **kwargs)
        result = payload["results"][0]
        if fault == "two":
            payload["results"].append(result)
        elif fault == "wrong_worker":
            result["verifier"] = "other"
        elif fault == "empty_observation":
            payload["results"] = [None]
        elif fault == "wrong_primary":
            payload["primary"]["accepted"] = not payload["primary"]["accepted"]
        elif fault == "invalid_bit":
            result["accepted"] = int(result["accepted"])
        else:
            result["agrees_with_primary"] = not result["agrees_with_primary"]
        return payload

    monkeypatch.setattr(replay, "run_shadow_verifiers", malformed)
    status, report = await _fixture_cli(replay, monkeypatch, capsys, [row])
    assert status == 1
    record = report["sets"]["fixture"]
    assert record["paired"] == 0 and record["errors_or_skips"] == 1


async def test_two_identical_calls_cannot_stand_in_for_two_distinct_prompts(
    replay, monkeypatch, capsys
):
    row = _two_sources(replay)
    row["answer"] *= 2
    status, report = await _fixture_cli(replay, monkeypatch, capsys, [row])
    assert status == 1
    ledger = report["sets"]["fixture"]["simulation_only"]
    assert ledger["simulated_calls"] == 2 and ledger["dispatch_mismatches"] == 1


async def test_accurate_meter_cannot_clear_a_real_shadow_timeout(replay, monkeypatch, capsys):
    release = threading.Event()
    original = replay.Worker._rules

    def stall(request):
        release.wait(0.2)
        return original(request)

    monkeypatch.setattr(replay.Worker, "_rules", staticmethod(stall))
    status, report = await _fixture_cli(replay, monkeypatch, capsys, [_two_sources(replay)])
    assert status == 1
    row = report["sets"]["fixture"]
    assert row["requests"] == 1 and row["paired"] == 0
    assert row["errors_or_skips"] == 1 and row["late"] == 1
    assert row["shadow_p95_ms"] >= 150
    assert row["simulation_only"]["simulated_calls"] == 1
    assert row["simulation_only"]["dispatch_mismatches"] == 0
