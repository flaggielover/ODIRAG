"""Synthetic ledgers only. No judge, tokenizer, private data, or external resources."""

from __future__ import annotations

import hashlib
import importlib
import json
from copy import deepcopy
from pathlib import Path

import pytest


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[3] / "scripts/eval"))
    return importlib.import_module("jdg_budget_preflight")


def key(n):
    return hashlib.sha256(str(n).encode()).hexdigest()


def pin(plan):
    return hashlib.sha256(json.dumps(plan).encode()).hexdigest()


def sample():
    claim = {
        "answer": key(1),
        "claim": key(2),
        "prompt": key(3),
        "evidence": [key(4), key(5)],
        "input_tokens": 501,
        "prompt_chars": 6000,
        "max_output_tokens": 300,
        "attempts": 2,
    }
    plan = {
        "schema": "jdg-simulation-v1",
        "model_revision": key(6),
        "tokenizer_revision": key(7),
        "currency": "CNY",
        "input_micros_per_million": 1000,
        "output_micros_per_million": 3001,
        "cap_micros": 4,
        "claims": [claim],
    }
    ledger = {
        "plan_sha256": pin(plan),
        "rows": [
            {
                "id": key(i + 10),
                "attempt": i,
                "state": state,
                "prompt": claim["prompt"],
                "evidence": claim["evidence"].copy(),
            }
            for i, state in enumerate(("timeout", "planned"), start=1)
        ],
    }
    return plan, ledger


def run(tool, root, plan, ledger, *, digest=None, raw=None):
    plan_file, ledger_file = root / "plan.json", root / "ledger.json"
    plan_file.write_text(json.dumps(plan))
    ledger_file.write_text(json.dumps(ledger) if raw is None else raw)
    return tool.main([str(plan_file), str(ledger_file), "--plan-sha256", digest or pin(plan)])


def result(capsys):
    report = json.loads(capsys.readouterr().out)
    assert report["simulation_only"] is True
    assert report["execution_authorized"] is False
    assert report["real_model_calls"] == 0
    return report


@pytest.mark.parametrize("cap,rc", [(0, 1), (3, 1), (4, 0), (5, 0)])
def test_round_up_each_direction_and_attempt(tool, tmp_path, capsys, cap, rc):
    plan, ledger = sample()
    plan["cap_micros"] = cap
    ledger["plan_sha256"] = pin(plan)
    assert run(tool, tmp_path, plan, ledger) == rc
    data = result(capsys)
    assert data["reserved_micros"] == 4
    assert data["attempts"] == 2 and data["retries"] == 1
    assert data["unsettled_micros"] == 2
    assert data["input_tokens"] == 1002 and data["output_cap_tokens"] == 600
    assert data["over_budget"] == (cap < 4)


def test_different_claims_share_one_answer_budget(tool, tmp_path, capsys):
    plan, ledger = sample()
    plan["cap_micros"] = 100
    extra = dict(plan["claims"][0], claim=key(20), prompt=key(21), attempts=1)
    plan["claims"].append(extra)
    ledger["rows"].append(dict(ledger["rows"][0], id=key(22), prompt=key(21), state="pending"))
    ledger["plan_sha256"] = pin(plan)
    assert run(tool, tmp_path, plan, ledger) == 1
    record = result(capsys)
    assert record["over_calls"] and not record["over_budget"]
    assert record["unsettled_micros"] == 4
    extra["answer"] = key(25)
    ledger["plan_sha256"] = pin(plan)
    assert run(tool, tmp_path, plan, ledger) == 0
    assert result(capsys)["answers"] == 2


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.clear(),
        lambda r: r.pop(),
        lambda r: r.reverse(),
        lambda r: r.append(r[1]),
        lambda r: r[0].update(state="settled"),
        lambda r: r[0].update(prompt=key(888)),
        lambda r: r[0].update(attempt=True),
        lambda r: r[1].update(id=r[0]["id"]),
        lambda r: r[1].update(attempt=1),
        lambda r: r[1].update(attempt=3),
        lambda r: r[1].update(evidence=[]),
        lambda r: r[1]["evidence"].reverse(),
        lambda r: r[1]["evidence"].append(key(90)),
        lambda r: r[1].update(text="private"),
    ],
)
def test_unbound_or_incomplete_attempt_rejected(tool, tmp_path, capsys, mutate):
    plan, ledger = sample()
    mutate(ledger["rows"])
    assert run(tool, tmp_path, plan, ledger) == 2
    assert result(capsys)["error"] == "invalid_preflight"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(cap_micros=True),
        lambda p: p.update(cap_micros=-1),
        lambda p: p.update(input_micros_per_million=0),
        lambda p: p.update(output_micros_per_million=0.01),
        lambda p: p.update(schema="other"),
        lambda p: p.update(currency=""),
        lambda p: p.update(tokenizer_revision="latest"),
        lambda p: p.update(claims=[]),
        lambda p: p["claims"].append(deepcopy(p["claims"][0])),
        lambda p: p["claims"].append(dict(p["claims"][0], prompt=key(80))),
        lambda p: p["claims"][0].update(prompt_chars=6001),
        lambda p: p["claims"][0].update(input_tokens=False),
        lambda p: p["claims"][0].update(input_tokens=0),
        lambda p: p["claims"][0].update(max_output_tokens=301),
        lambda p: p["claims"][0].update(evidence=[key(4)] * 2),
        lambda p: p["claims"][0].update(attempts=False),
    ],
)
def test_pinning_cannot_legitimize_invalid_plan(tool, tmp_path, capsys, mutate):
    plan, ledger = sample()
    mutate(plan)
    ledger["plan_sha256"] = pin(plan)
    assert run(tool, tmp_path, plan, ledger) == 2
    result(capsys)


def test_repriced_plan_requires_independent_pin_and_matching_ledger(tool, tmp_path, capsys):
    plan, ledger = sample()
    old = pin(plan)
    plan["input_micros_per_million"] += 1
    assert run(tool, tmp_path, plan, ledger) == 2
    result(capsys)
    ledger["plan_sha256"] = pin(plan)
    assert run(tool, tmp_path, plan, ledger, digest=old) == 2
    result(capsys)


@pytest.mark.parametrize(
    "raw",
    [
        "NaN",
        "[]",
        "1e500",
        '{"secret":"private"}',
        '{"plan_sha256":"secret","plan_sha256":"second"}',
    ],
)
def test_malformed_cli_emits_no_source(tool, tmp_path, capsys, raw):
    assert run(tool, tmp_path, *sample(), raw=raw) == 2
    data = result(capsys)
    assert "private" not in str(data) and "secret" not in str(data)
    assert str(tmp_path) not in str(data)


@pytest.mark.parametrize("later", ["timeout", "pending"])
def test_future_attempt_cannot_precede_historical_attempt(tool, tmp_path, capsys, later):
    plan, ledger = sample()
    ledger["rows"][0].update(state="planned")
    ledger["rows"][1].update(state=later)
    assert run(tool, tmp_path, plan, ledger) == 2
    result(capsys)


def test_duplicate_key_rejection_on_otherwise_valid_input(tool, tmp_path, capsys):
    plan, ledger = sample()
    raw = json.dumps(ledger).replace('"attempt": 1', '"attempt": 10, "attempt": 1')
    assert json.loads(raw) == ledger
    assert run(tool, tmp_path, plan, ledger, raw=raw) == 2
    result(capsys)


def test_exact_large_integer_charges_not_rounded_down(tool, tmp_path, capsys):
    plan, ledger = sample()
    unit = 2**53 + 1
    plan["input_micros_per_million"] = unit
    plan["claims"][0].update(input_tokens=1_000_000)
    plan["cap_micros"] = 2 * (unit + 1) - 1
    ledger["plan_sha256"] = pin(plan)
    assert run(tool, tmp_path, plan, ledger) == 1
    assert result(capsys)["reserved_micros"] == 2 * (unit + 1)
