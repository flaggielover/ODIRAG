"""Synthetic role and response cross-checks. No real registrations or questions."""

from __future__ import annotations

import hashlib
import importlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from . import test_ihs_preflight

formal = test_ihs_preflight.formal


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts" / "eval"))
    return importlib.import_module("ihs_handoff")


@pytest.fixture(scope="module")
def example(formal):
    pub, scores = deepcopy(formal)
    pin = pub["commitment_sha256"]
    roles = ("baseline", "candidate")
    runs = {
        role: {
            "run_sha256": sha(role.encode()),
            "corpus_sha256": sha(b"source"),
            "index_sha256": sha(b"index"),
        }
        for role in roles
    }
    inventory = dict(commitment_sha256=pin, run_sha256=runs["candidate"]["run_sha256"], outputs={})
    register = dict(commitment_sha256=pin, runs=runs, items={})
    ballots = {}
    for i, (key, pair) in enumerate(scores["pairs"].items()):
        links = register["items"][key] = dict(expected_behavior=pair["expected_behavior"])
        for role in roles:
            token = sha(f"blind/{i}/{role}".encode())[:32]
            score = pair[role]
            # The candidate actually refused an answerable question and
            # answered a refusal question. Neither flag comes from the label.
            if role == "candidate" and i == 0:
                score.update(
                    action="safe_refusal",
                    correct=False,
                    complete=False,
                    cited=0,
                    supported=0,
                )
            if role == "candidate" and i == len(scores["pairs"]) - 1:
                score.update(action="answer", cited=1, supported=1)
            digest = sha(f"response/{i}/{role}".encode())
            refused = score["action"] != "answer"
            links[role] = dict(blind_id=token, response_sha256=digest, refused=refused)
            ballots[token] = dict(response_sha256=digest, score=deepcopy(score))
            if role == "candidate":
                inventory["outputs"][key] = dict(response_sha256=digest, refused=refused)
    return pub, register, ballots, scores, inventory


def invoke(tool, tmp_path, example, change=None):
    args = []
    for name, data in zip(
        ("commitment", "register", "ballots", "scores", "inventory"),
        example,
        strict=True,
    ):
        raw = encode(data)
        path = tmp_path / name
        path.write_bytes(raw)
        digest = data["commitment_sha256"] if name == "commitment" else sha(raw)
        args.extend([f"--{name}", str(path), f"--expect-{name}-sha256", digest])
    if change:
        change()
    return tool.main(args)


def test_only_reconciles_and_never_reports_private_rows(tool, tmp_path, example, capsys):
    pub, register, ballots, scores, inventory = deepcopy(example)
    assert len(register["items"]) == 150 and len(ballots) == 300
    first, second, *_ = register["items"]
    assert scores["pairs"][first]["expected_behavior"] == "answer"
    assert inventory["outputs"][first]["refused"]
    # Identical response bytes are legitimate. Do not deduplicate votes.
    for key in (first, second):
        entry = register["items"][key]["baseline"]
        entry["response_sha256"] = ballots[entry["blind_id"]]["response_sha256"] = sha(b"same")
    scores["pairs"] = dict(reversed(list(scores["pairs"].items())))
    assert invoke(tool, tmp_path, (pub, register, ballots, scores, inventory)) == 0
    out = capsys.readouterr()
    assert not out.err
    assert json.loads(out.out) == {
        "pairs": 150,
        "ballots": 300,
        "scope": "mapping_only",
        "release_authorized": False,
    }


@pytest.mark.parametrize(
    "fault",
    [
        "score-swap",
        "behavior-swap",
        "swap-roles",
        "refusal",
        "run",
        "reuse",
        "response-swap",
        "same-run",
        "index",
        "corpus",
        "missing",
        "blind-reuse",
        "invalid-id",
        "grade-link",
        "extra-vote",
        "bool-count",
        "int-flag",
        "unknown",
        "pilot",
        "score-id",
        "blank-pin",
        "unsafe-action",
        "bad-digest",
        "grade-content",
        "unrelated",
    ],
)
def test_mapping_faults_even_with_new_file_pins(tool, tmp_path, example, capsys, fault):
    pub, register, ballots, scores, inventory = data = deepcopy(example)
    rows = scores["pairs"]
    a, b, *_ = rows
    outputs = inventory["outputs"]
    refs = register["items"]
    link = refs[a]["candidate"]
    ballot = ballots[link["blind_id"]]
    if fault == "score-swap":
        rows[a]["candidate"], rows[b]["candidate"] = (
            rows[b]["candidate"],
            rows[a]["candidate"],
        )
    elif fault == "behavior-swap":
        other = next(
            k for k, r in rows.items() if r["expected_behavior"] not in ("answer", "refuse")
        )
        rows[other]["expected_behavior"], rows[a]["expected_behavior"] = (
            rows[a]["expected_behavior"],
            rows[other]["expected_behavior"],
        )
    elif fault == "swap-roles":
        for row in rows.values():
            row["baseline"], row["candidate"] = row["candidate"], row["baseline"]
    elif fault == "refusal":
        outputs[a]["refused"] = False
    elif fault == "run":
        inventory["run_sha256"] = register["runs"]["baseline"]["run_sha256"]
    elif fault == "reuse":
        outputs[b] = outputs[a]
    elif fault == "response-swap":
        outputs[a], outputs[b] = outputs[b], outputs[a]
    elif fault == "same-run":
        register["runs"]["baseline"] = register["runs"]["candidate"]
    elif fault in ("index", "corpus"):
        register["runs"]["baseline"][fault + "_sha256"] = sha(b"other")
    elif fault == "missing":
        del refs[a]
    elif fault == "blind-reuse":
        link["blind_id"] = refs[b]["baseline"]["blind_id"]
    elif fault == "invalid-id":
        ballots["private-value"] = ballots.pop(link["blind_id"])
        link["blind_id"] = "private-value"
    elif fault == "grade-link":
        ballot["response_sha256"] = sha(b"other")
    elif fault == "extra-vote":
        ballots["a" * 32] = ballot
    elif fault == "bool-count":
        ballot["score"]["cited"] = False
    elif fault == "int-flag":
        link["refused"] = outputs[a]["refused"] = 1
    elif fault == "unknown":
        link["text"] = "private-value"
    elif fault == "pilot":
        pub["tier"] = "pilot"
    elif fault == "score-id":
        scores["commitment_sha256"] = sha(b"unrelated")
    elif fault == "blank-pin":
        register["commitment_sha256"] = ""
    elif fault == "unsafe-action":
        rows[a]["candidate"]["action"] = ballot["score"]["action"] = "answer"
    elif fault == "bad-digest":
        link["response_sha256"] = outputs[a]["response_sha256"] = ballot["response_sha256"] = (
            "invalid"
        )
    elif fault == "grade-content":
        ballot["score"]["privacy"] = True
    elif fault == "unrelated":
        inventory["commitment_sha256"] = sha(b"unrelated")
    else:
        raise AssertionError(fault)
    assert invoke(tool, tmp_path, data) == 2
    out = capsys.readouterr()
    assert not out.out and out.err == "Invalid handoff. No records released.\n"


@pytest.mark.parametrize("name", ["register", "inventory", "scores", "ballots"])
def test_independent_byte_pins(tool, tmp_path, example, name):
    path = tmp_path / name

    def edit():
        path.write_bytes(path.read_bytes() + b"\n")

    assert invoke(tool, tmp_path, example, edit) == 2


@pytest.mark.parametrize("raw", [b'{"abc":0,"abc":1}', b'{"x":1e309}', b"\xff"])
def test_reject_ambiguous_records_before_join(tool, raw):
    with pytest.raises(ValueError):
        tool.decode(raw, sha(raw))


@pytest.mark.parametrize(
    "fault",
    [
        "id-overlap",
        "missing-vote",
        "extra-output",
        "tampered-public",
        "unsafe-refusal",
        "invalid-root",
    ],
)
def test_independent_keys_and_action_boundaries(tool, tmp_path, example, fault, capsys):
    pub, register, votes, scores, inventory = data = deepcopy(example)
    key = next(iter(scores["pairs"]))
    candidate = register["items"][key]["candidate"]
    if fault == "id-overlap":
        votes[key] = votes.pop(candidate["blind_id"])
        candidate["blind_id"] = key
    elif fault == "missing-vote":
        del votes[candidate["blind_id"]]
    elif fault == "extra-output":
        inventory["outputs"]["private-value"] = {}
    elif fault == "tampered-public":
        pub["item_sha256"][key] = sha(b"changed")
    elif fault == "unsafe-refusal":
        grade = scores["pairs"][key]["candidate"]
        grade.update(action="unsafe_refusal", privacy=True)
        votes[candidate["blind_id"]]["score"] = deepcopy(grade)
        assert invoke(tool, tmp_path, data) == 0
        capsys.readouterr()
        inventory["outputs"][key]["refused"] = candidate["refused"] = False
    elif fault == "invalid-root":
        data = pub, register, [], scores, inventory
    assert invoke(tool, tmp_path, data) == 2
    result = capsys.readouterr()
    assert not result.out and result.err == "Invalid handoff. No records released.\n"


def test_one_snapshot_per_file(tool, tmp_path, example, monkeypatch):
    seen = []
    original = Path.read_bytes

    def read_once(path):
        assert path not in seen
        seen.append(path)
        raw = original(path)
        path.write_bytes(b"[]")
        return raw

    monkeypatch.setattr(Path, "read_bytes", read_once)
    assert invoke(tool, tmp_path, example) == 0
    assert len(seen) == 5
