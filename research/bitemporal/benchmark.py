"""CPU-only synthetic RP-6 replay. No service access or holdout loader."""

import argparse
import gc
import json
import platform
import tracemalloc
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from math import ceil
from random import Random
from time import perf_counter_ns as clock

from app.policy_intelligence.models import Evidence
from certificate import verify
from counting import Counting
from date_filter import date_filter
from incremental import Indexed
from model import Event, Log, Query
from naive import Panel
from ordered import Ordered
from reference import batch
from replay import export
from splice import Splice

DAY = date(2020, 1, 1)
SEED = 20261226
SLOTS = 12
SIZE = 24
LIMIT = 256
# Number of revised slots and length of interval, one query per day.
CASES = {"sparse": (1, 1), "partial": (3, 8), "global": (12, 24)}
METHODS = ("batch", "naive", "indexed", "no_guard", "counting")


def synthetic_rule(rng, slot, tick, start, span):
    sign = rng.choice(("support", "oppose", "withdraw")) if tick > 1 else "support"
    text = f"synthetic {slot} {tick} {sign}"
    return Event(
        ("p", str(slot), "r"),
        "A",
        "grant",
        tick,
        DAY + timedelta(days=start),
        DAY + timedelta(days=start + span),
        sign,
        rng.randrange(4),
        str(tick),
        text,
        Evidence(str(slot), 0, len(text), text),
        ("eligible",) if sign != "withdraw" and rng.randrange(2) else (),
        ("waiver",) if sign != "withdraw" and rng.randrange(2) else (),
    )


def workload(name, rounds):
    changes, width = CASES[name]
    rng = Random(SEED)
    facts = ((), (("eligible", True),), (("waiver", True),), (("eligible", False),))
    queries = tuple(
        Query("A", "grant", DAY + timedelta(days=i), facts[i % 4], "synthetic", True)
        for i in range(SIZE)
    )

    stream = [tuple(synthetic_rule(rng, s, 1, 0, SIZE) for s in range(SLOTS))]
    for tick in range(2, rounds + 2):
        start = rng.randrange(SIZE + 1 - width)
        stream.append(
            tuple(
                synthetic_rule(rng, s, tick, start, width)
                for s in rng.sample(range(SLOTS), changes)
            )
        )
    return queries, tuple(stream)


class Trial:
    """All full methods must emit the current panel and allow historical reads."""

    def __init__(self, method, queries):
        self.method = method
        self.queries = queries
        if method in ("naive", "splice"):
            engine = Panel if method == "naive" else Splice
            self.engine = engine.empty(queries)
            self.snapshots = {}
        elif method == "counting":
            self.engine = Counting(queries)
        elif method == "ordered":
            self.engine = Ordered(queries, fanout_limit=LIMIT)
        elif method in ("indexed", "no_guard"):
            self.engine = Indexed(
                queries, fanout_limit=LIMIT if method == "indexed" else SIZE * SLOTS
            )
        elif method == "batch":
            self.log = Log()
        else:
            raise ValueError(method)

    def advance(self, events):
        tick = events[0].recorded
        if self.method == "batch":
            self.log = self.log.append(*events)
            self.output = tuple(batch(self.log, q, tick) for q in self.queries)
            return sum(len(p.steps) for p in self.output)
        if self.method in ("naive", "splice"):
            self.engine, n = self.engine.update(*events)
            self.output = self.engine.proofs
            self.snapshots[tick] = self.output
            return n
        if self.method == "counting":
            joins = self.engine.update(*events)
            self.output = self.engine.statuses()
            return joins
        self.info = self.engine.update(*events)
        self.output = self.engine.proofs
        return self.info.evaluated

    def history(self, i, k):
        if self.method == "batch":
            return batch(self.log, self.queries[i], k)
        if self.method in ("naive", "splice"):
            return self.snapshots[k][i]
        if self.method == "counting":
            raise ValueError("no historical proofs")
        return self.engine.proof(i, k)


def audit(queries, stream):
    runners = {m: Trial(m, queries) for m in METHODS}
    counts = Counter()
    work = {m: [] for m in METHODS}
    affected, changed, rebuilt = [], [], []
    statuses = Counter()
    frozen = Log(tuple(e for events in stream for e in events))
    with date_filter(frozen) as visible:
        for events in stream:
            tick = events[0].recorded
            for method, runner in runners.items():
                work[method].append(runner.advance(events))
            expected = runners["batch"].output
            for method in ("naive", "indexed", "no_guard"):
                if runners[method].output != expected:
                    raise AssertionError((method, tick))
            info = runners["indexed"].info
            affected.append(len(info.affected))
            changed.append(len(info.decisions))
            rebuilt.append(info.rebuilt)
            for i, p in enumerate(runners["indexed"].output):
                codes = runners["counting"]
                rules = tuple(s.rule for s in p.steps)
                if not (
                    codes.output[i] == p.status
                    and rules == codes.engine.visible(i)
                    and rules == visible(p.query, tick)
                ):
                    raise AssertionError(("projection", i, tick))
                if not verify(export(p), frozen, p.query, tick):
                    raise AssertionError(("certificate", i, tick))
                counts["full_proofs"] += 1
                statuses[p.status] += 1
        for k in range(1, len(stream) + 1):
            i = k % len(queries)
            historical = runners["batch"].history(i, k)
            for method in ("indexed", "no_guard", "naive"):
                if historical != runners[method].history(i, k):
                    raise AssertionError(("history", method, i, k))
            counts["history"] += 1
    return {
        "verified": dict(counts),
        "status": dict(statuses),
        "evaluated": work,
        "affected": affected,
        "changed": changed,
        "rebuilt": rebuilt,
    }


def sample(method, queries, stream):
    gc.collect()
    start = clock()
    trial = Trial(method, queries)
    trial.advance(stream[0])
    init = clock() - start
    updates, reads = [], []
    for events in stream[1:]:
        start = clock()
        trial.advance(events)
        updates.append(clock() - start)
    if method != "counting":
        for k in range(1, len(stream) + 1):
            i = k % len(queries)
            start = clock()
            trial.history(i, k)
            reads.append(clock() - start)
    return {"init_ns": init, "update_ns": updates, "history_ns": reads}


def peak(method, queries, stream):
    gc.collect()
    tracemalloc.start()
    try:
        trial = Trial(method, queries)
        for events in stream:
            trial.advance(events)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def quantiles(ns):
    ordered = sorted(ns)
    return (
        [ordered[ceil(len(ordered) * p / 100) - 1] for p in (50, 95, 99)] if ns else []
    )


def experiment(name, rounds, repeats):
    queries, stream = workload(name, rounds)
    evidence = audit(queries, stream)
    samples = {m: [] for m in METHODS}
    for r in range(repeats):
        offset = r % len(METHODS)
        for method in METHODS[offset:] + METHODS[:offset]:
            samples[method].append(sample(method, queries, stream))
    summary = {}
    for method, runs in samples.items():
        summary[method] = {
            "init_ns": quantiles([v["init_ns"] for v in runs]),
            "update_ns": quantiles([x for v in runs for x in v["update_ns"]]),
            "history_ns": quantiles([x for v in runs for x in v["history_ns"]]),
            "peak_python_bytes": peak(method, queries, stream),
            "evaluated_total": sum(evidence["evaluated"][method][1:]),
        }
    return {
        "input_sha256": sha256(repr((queries, stream)).encode()).hexdigest(),
        "audit": evidence,
        "summary": summary,
        "samples": samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    if min(args.rounds, args.repeats) <= 0:
        parser.error("positive rounds and repeats required")
    print(
        json.dumps(
            {
                "python": platform.python_version(),
                "machine": platform.machine(),
                "seed": SEED,
                "queries": SIZE,
                "slots": SLOTS,
                "pair_budget": LIMIT,
                "rounds": args.rounds,
                "repeats": args.repeats,
                "cases": CASES,
            },
            sort_keys=True,
        ),
        flush=True,
    )
    for name in CASES:
        print(
            json.dumps(
                {name: experiment(name, args.rounds, args.repeats)}, sort_keys=True
            ),
            flush=True,
        )
