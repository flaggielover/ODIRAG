"""Matched inputs, full replay and archive integrity. No timing thresholds."""

import json
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from itertools import product
from pathlib import Path

import pytest
from benchmark import SIZE, Trial, quantiles, workload
from scaling import FANOUTS, METHODS, SEEDS, WIDTHS, audit, paired
from test_reference import DAY, Q, event

RESULTS = Path(__file__).parent / "results"


def test_fixed_writes_and_matched_non_temporal_fields():
    queries, reference = paired(7, 4, 1)
    for slots, fanout in product(WIDTHS, FANOUTS):
        panel, stream = paired(7, slots, fanout)
        assert panel == queries
        assert len(stream[0]) == 48
        assert sum(e.start <= queries[0].valid < e.end for e in stream[0]) == slots
        for tick, (original, actual) in enumerate(zip(reference, stream, strict=True)):
            for a, b in zip(original, actual, strict=True):
                assert a == replace(b, start=a.start, end=a.end)
                if tick:
                    assert sum(b.start <= q.valid < b.end for q in panel) == fanout


@pytest.mark.parametrize("slots,fanout", [(3, 1), (49, 1), (12, 0), (12, SIZE + 1)])
def test_invalid_shape(slots, fanout):
    with pytest.raises(ValueError):
        paired(7, slots, fanout)


@pytest.mark.parametrize("slots,fanout", [(4, 1), (48, SIZE)])
def test_replay_counts_exclude_initial_rebuild(slots, fanout):
    counts = audit(*paired(9803, slots, fanout, rounds=2))
    assert counts["history"] == counts["certificates"] == 3 * SIZE
    assert counts["batch"] == 2 * SIZE * slots
    assert counts["naive"] == 2 * fanout * slots
    assert counts["indexed"] == counts["splice"] == counts["affected"] == 2 * fanout


def test_splice_inserts_replaces_and_retains_counterevidence():
    queries = (Q, replace(Q, valid=DAY - timedelta(days=1)))
    control, oracle = (Trial(name, queries) for name in ("splice", "batch"))
    stream = [
        (event("z"), event("a")),
        (replace(event("a", 2, "withdraw"), start=DAY),),
        (event("b", 3, "oppose"), event("y", 3, unless=("exempt",))),
        (event("z", 4, "withdraw"),),
    ]
    for delta, expected in zip(stream, [4, 1, 4, 2], strict=True):
        oracle.advance(delta)
        assert control.advance(delta) == expected
        assert control.output == oracle.output
    assert control.history(0, 2).status == "support"
    assert control.history(0, 3).status == "conflict"
    assert control.history(0, 4).status == "unknown"
    for i, k in product(range(2), range(1, 5)):
        assert control.history(i, k) == oracle.history(i, k)


def test_original_workload_fingerprints():
    with (RESULTS / "20261226-cpu.jsonl").open() as f:
        meta = json.loads(next(f))
        for line in f:
            ((name, data),) = json.loads(line).items()
            source = workload(name, meta["rounds"])
            assert sha256(repr(source).encode()).hexdigest() == data["input_sha256"]


@pytest.mark.parametrize(
    "suffix,methods",
    [("scaling", METHODS), ("freeze", ("splice", "indexed", "ordered"))],
)
def test_scaling_archive(suffix, methods):
    with (RESULTS / f"20261226-{suffix}.jsonl").open() as f:
        header = json.loads(next(f))
        assert sorted(map(tuple, header["cells"])) == sorted(
            product(SEEDS, WIDTHS, FANOUTS)
        )
        for cell, row in zip(header["cells"], map(json.loads, f), strict=True):
            assert [row[k] for k in ("seed", "slots", "fanout")] == cell
            assert row["rounds"] == 60
            assert (
                sha256(repr(paired(*cell)).encode()).hexdigest() == row["input_sha256"]
            )
            assert row["audit"]["history"] == row["audit"]["certificates"] == SIZE * 61
            assert set(row["samples"]) == set(methods)
            assert row["audit"]["indexed"] == row["audit"]["splice"] == cell[2] * 60
            if "ordered" in methods:
                assert row["audit"]["ordered"] == cell[2] * 60
            for name in methods:
                runs = row["samples"][name]
                assert len(runs) == 3
                summary = row["summary"][name]
                assert quantiles([run["init_ns"] for run in runs]) == summary["init_ns"]
                for field, n in (("update_ns", 60), ("history_ns", 61)):
                    assert all(len(run[field]) == n for run in runs)
                    assert (
                        quantiles([v for run in runs for v in run[field]])
                        == summary[field]
                    )
