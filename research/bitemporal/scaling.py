"""Paired full-proof comparison. Single-process synthetic inputs only."""

import argparse
import json
import platform
from collections import Counter
from contextlib import ExitStack
from hashlib import sha256
from itertools import product
from random import Random
from time import perf_counter_ns as clock
from unittest.mock import patch

from benchmark import SIZE, Trial, peak, quantiles, sample, synthetic_rule, workload
from certificate import verify
from incremental import Indexed, _Row
from model import Log
from replay import export

SEEDS = (7, 9803, 20261226)
WIDTHS = (4, 12, 48)
FANOUTS = (1, 6, 24)
METHODS = ("naive", "splice", "indexed")


def paired(seed, slots, fanout, rounds=60):
    if not (4 <= slots <= max(WIDTHS) and 1 <= fanout <= SIZE):
        raise ValueError("unsupported panel shape")
    queries, _ = workload("sparse", 0)
    rng = Random(seed)
    initial = tuple(
        synthetic_rule(rng, s, 1, 0 if s < slots else SIZE, SIZE)
        for s in range(max(WIDTHS))
    )
    stream = [initial]
    for tick in range(2, rounds + 2):
        # Draw the same uniform fraction even when there is just one possible start.
        start = int(rng.random() * (SIZE - fanout + 1))
        stream.append((synthetic_rule(rng, rng.randrange(4), tick, start, fanout),))
    return queries, tuple(stream)


def audit(queries, stream, methods=METHODS):
    frozen = Log(tuple(e for delta in stream for e in delta))
    runs = {m: Trial(m, queries) for m in (*methods, "batch")}
    counts = Counter()
    for events in stream:
        k = events[0].recorded
        for name, run in runs.items():
            steps = run.advance(events)
            if k > 1:
                counts[name] += steps
        expected = runs["batch"].output
        for name in methods:
            if runs[name].output != expected:
                raise AssertionError(("proof", name, k))
        report = runs["indexed"].info
        if "ordered" in runs and runs["ordered"].info != report:
            raise AssertionError(("impact", k))
        if k > 1:
            if report.rebuilt:
                raise AssertionError("unexpected recovery")
            counts["affected"] += len(report.affected)
            counts["changed"] += len(report.decisions)
        for proof in expected:
            if not verify(export(proof), frozen, proof.query, k):
                raise AssertionError(("certificate", k))
            counts["certificates"] += 1
    # Re-read every position after the entire stream, including superseded versions.
    for k in range(1, len(stream) + 1):
        for i in range(len(queries)):
            historical = runs["batch"].history(i, k)
            if any(runs[name].history(i, k) != historical for name in methods):
                raise AssertionError(("history", k, i))
            counts["history"] += 1
    return dict(counts)


def diagnose(queries, stream):
    """Separate instrumented run. Only non-nested sections are summed."""
    trial = Trial("indexed", queries)
    trial.advance(stream[0])
    elapsed = Counter()

    def timed(fn, label):
        def measure(*args, **kwargs):
            start = clock()
            result = fn(*args, **kwargs)
            elapsed[label] += clock() - start
            return result

        return measure

    with ExitStack() as stack:
        for cls, name in (
            (Log, "append"),
            (Indexed, "_route"),
            (_Row, "put"),
            (_Row, "freeze"),
        ):
            stack.enter_context(
                patch.object(cls, name, timed(getattr(cls, name), name))
            )
        stack.enter_context(
            patch.object(
                Indexed, "proofs", property(timed(Indexed.proofs.fget, "proofs"))
            )
        )
        start = clock()
        for delta in stream[1:]:
            trial.advance(delta)
        elapsed["other"] = clock() - start - sum(elapsed.values())
    return dict(elapsed)


def experiment(seed, slots, fanout, rounds=60, methods=METHODS):
    queries, stream = paired(seed, slots, fanout, rounds)
    evidence = audit(queries, stream, methods)
    samples = {m: [] for m in methods}
    for i in range(len(methods)):
        for name in methods[i:] + methods[:i]:
            samples[name].append(sample(name, queries, stream))
    summary = {}
    for name, runs in samples.items():
        summary[name] = {
            "init_ns": quantiles([v["init_ns"] for v in runs]),
            "update_ns": quantiles([x for v in runs for x in v["update_ns"]]),
            "history_ns": quantiles([x for v in runs for x in v["history_ns"]]),
            "peak_python_bytes": peak(name, queries, stream),
        }
    return {
        "seed": seed,
        "slots": slots,
        "fanout": fanout,
        "rounds": rounds,
        "input_sha256": sha256(repr((queries, stream)).encode()).hexdigest(),
        "audit": evidence,
        "indexed_diagnostic_ns": diagnose(queries, stream),
        "samples": samples,
        "summary": summary,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    selected = ("splice", "indexed", "ordered") if args.freeze else METHODS
    cells = list(product(SEEDS, WIDTHS, FANOUTS))
    Random(20261226).shuffle(cells)
    print(
        json.dumps(
            {
                "python": platform.python_version(),
                "machine": platform.machine(),
                "queries": SIZE,
                "methods": selected,
                "cells": cells,
            }
        ),
        flush=True,
    )
    for cell in cells:
        print(
            json.dumps(experiment(*cell, methods=selected), sort_keys=True), flush=True
        )
