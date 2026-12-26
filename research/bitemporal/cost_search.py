"""RP-5. Optimize a panel's display index, retaining every verified certificate."""

import json
from collections.abc import Mapping
from dataclasses import dataclass

from certificate import verify
from model import Log, Query

Source = tuple[str, str]  # (document_id, version), unique content in a trusted Log
Requests = tuple[tuple[Query, int], ...]


@dataclass(frozen=True)
class Selection:
    certificates: tuple[str, ...]
    sources: tuple[Source, ...]
    cost: int
    nodes: int
    proven_optimal: bool


@dataclass(frozen=True)
class _Cover:
    sources: frozenset[Source]
    required: frozenset[Source]
    targets: tuple[frozenset[Source], ...]

    def feasible(self, chosen):
        return self.required <= chosen <= self.sources and all(
            not chosen.isdisjoint(group) for group in self.targets
        )


def _cover(log: Log, requests: Requests, certificates: tuple[str, ...]) -> _Cover:
    if (
        not requests
        or type(certificates) is not tuple
        or len(requests) != len(certificates)
    ):
        raise ValueError("expected one certificate per trusted request")
    sources, required, targets = set(), set(), []
    for (query, cutoff), wire in zip(requests, certificates, strict=True):
        if not verify(wire, log, query, cutoff):
            raise ValueError("unverified certificate")
        proof = json.loads(wire)
        status = proof["status"]
        winners = {}
        for step in proof["steps"]:
            rule = step["rule"]
            source = (rule["evidence"]["document_id"], rule["version"])
            sources.add(source)
            if step["state"] != "active" or rule["effect"] != status:
                # Includes every step for unknown and conflict.
                required.add(source)
                continue
            if rule["unless"]:
                required.add(source)
            winners.setdefault(rule["priority"], set()).add(source)
        if status in ("support", "oppose"):
            targets.append(frozenset(winners[max(winners)]))
    return _Cover(frozenset(sources), frozenset(required), tuple(targets))


def is_minimal(
    log: Log,
    requests: Requests,
    certificates: tuple[str, ...],
    sources: tuple[Source, ...],
) -> bool:
    """Audit inclusion minimality only. Invalid certificates raise ValueError."""
    cover = _cover(log, requests, certificates)
    chosen = frozenset(sources)
    return (
        len(chosen) == len(sources)
        and cover.feasible(chosen)
        and all(not cover.feasible(chosen - {s}) for s in chosen - cover.required)
    )


def search(
    log: Log,
    requests: Requests,
    certificates: tuple[str, ...],
    costs: Mapping[Source, int],
    *,
    max_nodes: int,
) -> Selection:
    """Minimize (cost, count, sorted sources) within a DFS node budget."""
    if type(max_nodes) is not int or max_nodes < 0:
        raise ValueError("expected a nonnegative integer node budget")
    cover = _cover(log, requests, certificates)
    prices = dict(costs)
    if prices.keys() != cover.sources or any(
        type(c) is not int or c < 0 for c in prices.values()
    ):
        raise ValueError(
            "price every visible source version in nonnegative integer units"
        )

    def order(source):
        return prices[source], source

    def rank(chosen):
        return sum(prices[s] for s in chosen), len(chosen), tuple(sorted(chosen))

    def reduce(chosen):
        for source in sorted(chosen - cover.required, key=order, reverse=True):
            if cover.feasible(chosen - {source}):
                chosen = chosen - {source}
        return chosen

    # Give even a zero-node run a feasible, inclusion-minimal incumbent.
    best = rank(reduce(cover.sources))
    stack = [(cover.required, frozenset())]
    nodes = 0
    while stack and nodes < max_nodes:
        chosen, excluded = stack.pop()
        nodes += 1
        remaining = [g - excluded for g in cover.targets if chosen.isdisjoint(g)]
        if not remaining:
            best = min(best, rank(reduce(chosen)))
            continue
        pivot = min(remaining, key=len)
        if not pivot:
            continue
        # One source may discharge many obligations. Never sum their lower bounds.
        lower = max(min(prices[s] for s in group) for group in remaining)
        if sum(prices[s] for s in chosen) + lower > best[0]:
            continue
        # Binary partition avoids pushing every prefix of a wide pivot.
        choice = frozenset({min(pivot, key=order)})
        stack.append((chosen, excluded | choice))
        stack.append((chosen | choice, excluded))
    return Selection(certificates, best[2], best[0], nodes, not stack)
