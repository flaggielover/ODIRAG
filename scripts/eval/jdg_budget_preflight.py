"""WP-JDG: check a *synthetic* attempt ledger against a pinned price and prompt plan.

Offline arithmetic only. No judge, model client, tokenizer, credentials or dispatch.
Never grants execution rights, including on exit 0.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

Row = dict[str, Any]
PLAN = {
    "schema",
    "model_revision",
    "tokenizer_revision",
    "currency",
    "cap_micros",
    "input_micros_per_million",
    "output_micros_per_million",
    "claims",
}
CLAIM = {
    "answer",
    "claim",
    "prompt",
    "evidence",
    "input_tokens",
    "prompt_chars",
    "max_output_tokens",
    "attempts",
}
ATTEMPT = {"id", "attempt", "state", "prompt", "evidence"}
LIMIT_BYTES = 16 * 1024 * 1024
MILLION = 1_000_000


def _unique(pairs: list[tuple[str, Any]]) -> Row:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def _load(path: Path) -> bytes:
    with path.open("rb") as f:
        data = f.read(LIMIT_BYTES + 1)
    if len(data) > LIMIT_BYTES:
        raise ValueError("oversized record")
    return data


def _row(value: Any, fields: set[str]) -> Row:
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError("schema mismatch")
    return value


def _list(value: Any) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise ValueError("empty collection")
    return value


def _digest(value: str) -> str:
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("invalid digest")
    return value


def _integer(value: int, *, lo: int = 1, hi: int = 2**63 - 1) -> int:
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError("out of range")
    return value


def _parse(data: bytes, fields: set[str]) -> Row:
    return _row(json.loads(data.decode("utf-8"), object_pairs_hook=_unique), fields)


def _validate_claims(plan: Row) -> dict[str, Row]:
    if plan["schema"] != "jdg-simulation-v1" or not re.fullmatch(
        "[A-Z]{3}", plan["currency"]
    ):
        raise ValueError("unknown plan")
    _digest(plan["model_revision"])
    _digest(plan["tokenizer_revision"])
    _integer(plan["input_micros_per_million"])
    _integer(plan["output_micros_per_million"])
    _integer(plan["cap_micros"], lo=0)
    identities = set()
    claims = {}
    for item in _list(plan["claims"]):
        row = _row(item, CLAIM)
        identity = _digest(row["answer"]), _digest(row["claim"])
        prompt = _digest(row["prompt"])
        if identity in identities or prompt in claims:
            raise ValueError("duplicate claim or prompt")
        evidence = [_digest(key) for key in _list(row["evidence"])]
        if len(evidence) != len(set(evidence)):
            raise ValueError("duplicate evidence")
        _integer(row["prompt_chars"], hi=6000)
        _integer(row["input_tokens"])
        _integer(row["max_output_tokens"], hi=300)
        _integer(row["attempts"])
        identities.add(identity)
        claims[prompt] = row
    return claims


def _reserve(claim: Row, plan: Row) -> int:
    # Round UP each component of each attempt. Never turn chars into tokens.
    incoming = claim["input_tokens"] * plan["input_micros_per_million"]
    outgoing = claim["max_output_tokens"] * plan["output_micros_per_million"]
    return int(
        (incoming + MILLION - 1) // MILLION + (outgoing + MILLION - 1) // MILLION
    )


def _account(plan: Row, claims: dict[str, Row], ledger: Row) -> Row:
    seen = set()
    planned = set()
    attempts: Counter[str] = Counter()
    answers: Counter[str] = Counter()
    reserved = unsettled = inputs = outputs = 0
    for item in _list(ledger["rows"]):
        row = _row(item, ATTEMPT)
        uid = _digest(row["id"])
        prompt = _digest(row["prompt"])
        claim = claims[prompt]
        if uid in seen or row["evidence"] != claim["evidence"]:
            raise ValueError("reused attempt or unbound evidence")
        if row["state"] not in ("timeout", "pending", "planned"):
            raise ValueError("unknown billing state")
        attempts[prompt] += 1
        if attempts[prompt] != _integer(row["attempt"]):
            raise ValueError("retry out of sequence")
        seen.add(uid)
        answers[claim["answer"]] += 1
        amount = _reserve(claim, plan)
        reserved += amount
        if row["state"] == "planned":
            planned.add(prompt)
        elif prompt in planned:
            raise ValueError("historical attempt after a future attempt")
        else:
            unsettled += amount
        inputs += claim["input_tokens"]
        outputs += claim["max_output_tokens"]
    if any(attempts[key] != claim["attempts"] for key, claim in claims.items()):
        raise ValueError("incomplete or extra attempts")
    return {
        "answers": len(answers),
        "attempts": len(seen),
        "retries": len(seen) - len(claims),
        "input_tokens": inputs,
        "output_cap_tokens": outputs,
        "reserved_micros": reserved,
        "unsettled_micros": unsettled,
        "currency": plan["currency"],
        "cap_micros": plan["cap_micros"],
        "over_budget": reserved > plan["cap_micros"],
        "over_calls": max(answers.values()) > 2,
    }


def _audit(plan_bytes: bytes, ledger_bytes: bytes, pin: str) -> Row:
    if hashlib.sha256(plan_bytes).hexdigest() != pin:
        raise ValueError("unexpected price or prompt plan")
    plan = _parse(plan_bytes, PLAN)
    claims = _validate_claims(plan)
    ledger = _parse(ledger_bytes, {"plan_sha256", "rows"})
    if ledger["plan_sha256"] != pin:
        raise ValueError("wrong ledger")
    return {
        "plan_sha256": pin,
        "ledger_sha256": hashlib.sha256(ledger_bytes).hexdigest(),
        **_account(plan, claims, ledger),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("--plan-sha256", required=True)
    args = parser.parse_args(argv)
    record: Row = {
        "simulation_only": True,
        "execution_authorized": False,
        "real_model_calls": 0,
    }
    try:
        record.update(_audit(_load(args.plan), _load(args.ledger), args.plan_sha256))
        status = int(record["over_budget"] or record["over_calls"])
    except (ValueError, KeyError, TypeError, OSError, OverflowError, RecursionError):
        record["error"] = "invalid_preflight"
        status = 2
    print(json.dumps(record, sort_keys=True, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
