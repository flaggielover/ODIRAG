"""RP-5 v0. Verify replay.export JSON against externally supplied trusted inputs.

No solver, evaluator, cache or claimed list of applicable rules is trusted.
This verifier accepts the exact canonical wire format, not arbitrary JSON.
"""

import json
from dataclasses import asdict
from hashlib import sha256

from model import Log, Query


def _conditions(rule, facts):
    missing, failed = [], []
    for key in rule.requires + rule.unless:
        if key not in facts:
            missing.append(key)
        elif facts[key] == (key in rule.unless):
            failed.append(key)
    state = "active"
    if rule.effect == "withdraw":
        state = "withdrawn"
    elif failed:
        state = "blocked"
    elif missing:
        state = "pending"
    return state, sorted(missing), sorted(failed)


def _verdict(checked, complete):
    if not complete:
        return "unknown"
    # Scan priority bands in order. Pending rules can veto an opposing
    # resolution but cannot invent a conflict or an active rule.
    unresolved = set()
    for rank in sorted(checked, reverse=True):
        active = checked[rank].get("active", set())
        unresolved.update(checked[rank].get("pending", ()))
        if len(active) == 2:
            return "conflict"
        if active:
            return "unknown" if unresolved - active else next(iter(active))
    return "unknown"


def verify(wire: str, log: Log, query: Query, cutoff: int) -> bool:
    """Require externally frozen log, facts, scope, effective day and cutoff."""
    if type(wire) is not str or type(cutoff) is not int or not 0 <= cutoff <= log.head:
        return False
    seen = set()
    steps, checked = [], {}
    facts = dict(query.facts)
    for event in sorted(log.events, key=lambda e: -e.recorded):
        if event.recorded > cutoff or event.slot in seen:
            continue
        if event.region != query.region or event.claim != query.claim:
            continue
        if not event.start <= query.valid < event.end:
            continue
        seen.add(event.slot)
        state, missing, failed = _conditions(event, facts)
        checked.setdefault(event.priority, {}).setdefault(state, set()).add(
            event.effect
        )
        rule = asdict(event)
        rule["text_sha256"] = sha256(event.text.encode("utf-8")).hexdigest()
        steps.append(
            {"rule": rule, "state": state, "missing": missing, "failed": failed}
        )
    expected = {
        "query": asdict(query),
        "cutoff": cutoff,
        "steps": sorted(steps, key=lambda s: s["rule"]["slot"]),
        "status": _verdict(checked, query.complete),
    }
    # Exact comparison also rejects duplicate keys, 1 == True, hidden fields,
    # non-canonical dates, reordered steps and trailing content. Never load wire.
    return wire == json.dumps(expected, default=str, ensure_ascii=False, sort_keys=True)
