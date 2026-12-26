"""Synthetic formal structure only. No human material."""

from __future__ import annotations

import hashlib
import importlib
import json
import stat
from copy import deepcopy
from pathlib import Path

import pytest

from . import test_independent_set_tool as fixture


@pytest.fixture
def g4(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts/eval"))
    return importlib.import_module("ihs_g4_sample")


def _pin(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    root = tmp_path_factory.mktemp("g4-synthetic")
    plan = fixture._formal_plan()
    items = fixture._plan_set(plan, prefix="synthetic", seed=115)
    code, _, _ = fixture._seal_sized(root, items, plan)
    assert code == 0
    pub = json.loads(fixture._outputs(root, "formal")["commitment"].read_text())
    rows = {
        k: {"response_sha256": _pin(str(i).encode()), "refused": i % 4 == 0}
        for i, k in enumerate(pub["item_sha256"])
    }
    return pub, {
        "outputs": rows,
        "commitment_sha256": pub["commitment_sha256"],
        "run_sha256": "f" * 64,
    }


def _draw(g4, pub, manifest, seed="1" * 64):
    raw = json.dumps(manifest).encode()
    return g4.draw(pub, raw, pub["commitment_sha256"], _pin(raw), seed)


def test_exact_sample_from_actual_decisions(g4, synthetic):
    pub, manifest = synthetic
    packet = _draw(g4, pub, manifest)
    assert packet == _draw(g4, pub, manifest)
    assert packet["reviews"].keys() != _draw(g4, pub, manifest, "2" * 64)["reviews"].keys()
    assert len(packet["reviews"]) == 30
    assert sum(manifest["outputs"][k]["refused"] for k in packet["reviews"]) == 10
    assert all(r["serious_error"] is None for r in packet["reviews"].values())


@pytest.mark.parametrize(
    "defect",
    [
        "missing",
        "extra",
        "few_refusals",
        "few_answers",
        "integer",
        "free_text",
        "wrong_run",
        "binding",
        "pilot",
        "digest",
        "seed",
    ],
)
def test_invalid_inventory(g4, synthetic, defect):
    pub, m = deepcopy(synthetic)
    outputs = m["outputs"]
    first = next(iter(outputs.values()))
    seed = "1" * 64
    if defect == "missing":
        outputs.popitem()
    if defect == "extra":
        outputs["d" * 32] = first
    if defect in ("few_refusals", "few_answers"):
        for i, row in enumerate(outputs.values()):
            row["refused"] = i < 9 if defect == "few_refusals" else i >= 19
    if defect == "integer":
        first["refused"] = 1
    if defect == "free_text":
        first["answer"] = "private"
    if defect == "wrong_run":
        m["run_sha256"] = "invalid"
    if defect == "binding":
        m["commitment_sha256"] = "c" * 64
    if defect == "pilot":
        pub["tier"] = "pilot"
    if defect == "digest":
        pub["set_sha256"] = "c" * 64
        m["commitment_sha256"] = pub["commitment_sha256"] = fixture.ihs.commitment_sha256(pub)
    if defect == "seed":
        seed = "1" * 63
    with pytest.raises(ValueError):
        _draw(g4, pub, m, seed)


@pytest.mark.parametrize(
    "defect",
    [
        "missing",
        "extra",
        "partial",
        "changed",
        "rename",
        "numeric",
        "switched",
        "resample",
        "notes",
    ],
)
def test_missing_or_substituted_review_is_rejected(g4, synthetic, defect):
    packet = _draw(g4, *synthetic)
    review = deepcopy(packet)
    rows = review["reviews"]
    for row in rows.values():
        row["serious_error"] = False
    first = next(iter(rows.values()))
    if defect == "missing":
        rows.popitem()
    if defect == "extra":
        rows["d" * 32] = first
    if defect == "partial":
        first["serious_error"] = None
    if defect == "changed":
        first["response_sha256"] = "b" * 64
    if defect == "rename":
        rows["d" * 32] = rows.popitem()[1]
    if defect == "numeric":
        first["refused"] = int(first["refused"])
    if defect == "switched":
        review["run_sha256"] = "c" * 64
    if defect == "resample":
        review["seed"] = "a" * 64
    if defect == "notes":
        first["reason"] = "private"
    with pytest.raises(ValueError):
        g4.reconcile(packet, review)


def test_private_cli_no_overwrite_and_aggregate_only(g4, synthetic, tmp_path, capsys):
    pub, m = synthetic
    raw = json.dumps(m).encode()
    source = tmp_path / "private-source"
    source.write_bytes(raw)
    commitment = tmp_path / "public"
    commitment.write_text(json.dumps(pub))
    packet = tmp_path / "private-out"
    args = [
        "--inventory",
        str(source),
        "--expect-inventory-sha256",
        _pin(raw),
        "--commitment",
        str(commitment),
        "--expect-commitment-sha256",
        pub["commitment_sha256"],
        "--seed",
        "1" * 64,
    ]
    create = [*args, "--out", str(packet)]
    verify = [*args, "--review", str(packet)]
    assert g4.main(create) == 0
    assert stat.S_IMODE(packet.stat().st_mode) == 0o600
    before = packet.read_text()
    assert g4.main(create) == 2
    assert packet.read_text() == before
    assert g4.main(verify) == 2
    capsys.readouterr()
    checked = json.loads(before)
    for row in checked["reviews"].values():
        row["serious_error"] = False
    for serious in (False, True):
        next(iter(checked["reviews"].values()))["serious_error"] = serious
        packet.write_text(json.dumps(checked))
        assert g4.main(verify) == int(serious)
        out, err = capsys.readouterr()
        assert not err
        assert all(key not in out for key in m["outputs"])
        report = json.loads(out)
        assert report["serious_errors"] == int(serious)
        assert not report["release_authorized"] and not report["owner_signature_verified"]
    source.write_bytes(raw + b" ")
    assert g4.main(verify) == 2
    source.write_text('{"private":true,"private":true}')
    create[3] = _pin(source.read_bytes())
    packet.unlink()
    assert g4.main(create) == 2 and not packet.exists()
    out, err = capsys.readouterr()
    assert not out and "private" not in err
