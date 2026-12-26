"""Full-scan RP-2 oracle. Do not import into an incremental implementation."""

from model import Event, Log, Proof, Query, Step


def inspect(rule: Event, facts: dict[str, bool]) -> Step:
    expected = {key: True for key in rule.requires}
    expected.update({key: False for key in rule.unless})
    missing = tuple(sorted(expected.keys() - facts.keys()))
    failed = tuple(
        sorted(k for k in expected.keys() & facts.keys() if facts[k] != expected[k])
    )
    if rule.effect == "withdraw":
        state = "withdrawn"
    elif failed:
        state = "blocked"
    elif missing:
        state = "pending"
    else:
        state = "active"
    return Step(rule, state, missing, failed)


def decide(steps: tuple[Step, ...], complete: bool) -> str:
    active = [s.rule for s in steps if s.state == "active"]
    if not complete or not active:
        return "unknown"
    level = max(r.priority for r in active)
    winners = {r.effect for r in active if r.priority == level}
    if len(winners) != 1:
        return "conflict"
    if any(
        s.state == "pending"
        and s.rule.priority >= level
        and s.rule.effect not in winners
        for s in steps
    ):
        return "unknown"
    return winners.pop()


def batch(log: Log, query: Query, cutoff: int) -> Proof:
    if type(cutoff) is not int or not 0 <= cutoff <= log.head:
        raise ValueError("unpublished knowledge snapshot")
    current = {}
    for e in log.events:
        if (e.region, e.claim) != (query.region, query.claim):
            continue
        if (
            e.recorded <= cutoff
            and e.start <= query.valid < e.end
            and (e.slot not in current or current[e.slot].recorded < e.recorded)
        ):
            current[e.slot] = e
    facts = dict(query.facts)
    steps = tuple(inspect(current[key], facts) for key in sorted(current))
    return Proof(query, cutoff, decide(steps, query.complete), steps)
