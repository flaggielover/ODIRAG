import json
import runpy
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
BASE = runpy.run_path(str(ROOT / "scripts/dev/isolated_baseline.py"))
REFERENCE = ROOT / "docs/v2/results/wp0_manifest.json"


@pytest.mark.parametrize(
    "key",
    [
        "revision",
        "image",
        "config_hash",
        "source_hash",
        "corpus_generation",
        "result_hash",
        "runner_sha256",
    ],
)
def test_reference_identity(key):
    expected = json.loads(REFERENCE.read_text())
    assert BASE["digest"](expected["configuration"]) == expected["config_hash"]
    BASE["verify"](expected, expected)
    with pytest.raises(ValueError, match=key):
        BASE["verify"](expected | {key: "changed"}, expected)


def test_comparison_retains_all_cases_cost_and_quality():
    variant = {
        "metrics": {"p95_latency_ms": 1, "citation_accuracy": 0.5, "average_cost": 0},
        "cases": [1],
    }
    run = {
        "fixed": {"suite": 396},
        "experiment": {"baseline": variant, "candidate": variant},
    }
    second = deepcopy(run)
    second["experiment"]["baseline"]["metrics"]["p95_latency_ms"] = 12
    assert BASE["compare"]([run, second]) == BASE["compare"]([run, run])
    for key in ("citation_accuracy", "average_cost"):
        drift = deepcopy(second)
        drift["experiment"]["candidate"]["metrics"][key] = 1
        with pytest.raises(ValueError):
            BASE["compare"]([run, drift])
    second["experiment"]["baseline"]["cases"].clear()
    with pytest.raises(ValueError):
        BASE["compare"]([run, second])


def test_snapshot_must_match_its_digest():
    expected = json.loads(REFERENCE.read_text())
    corrupt = deepcopy(expected)
    corrupt["configuration"]["settings"]["untrusted_content_mode"] = "observe"
    with pytest.raises(ValueError, match="snapshot"):
        BASE["verify"](expected, corrupt)


def test_rejected_replay_cannot_publish_a_reference(tmp_path, monkeypatch):
    import subprocess
    import sys

    reference = json.loads(REFERENCE.read_text())
    bad = tmp_path / "drift.json"
    bad.write_text(json.dumps(reference | {"result_hash": "drift"}))
    destination = tmp_path / "run"
    image = {
        "Id": reference["image"],
        "Config": {
            "Env": [],
            "Labels": {"org.opencontainers.image.revision": reference["revision"]},
        },
    }
    metrics = {"p50_latency_ms": 1, "p95_latency_ms": 2}
    variant = {"metrics": metrics, "cases": []}
    run = {
        "fixed": {},
        "experiment": dict(baseline=variant, candidate=variant, has_regression=False),
    }

    def invoke(argv, **kwargs):
        if argv[0] == "git":
            return "" if kwargs.get("text") else b""
        if argv[1] == "image":
            return json.dumps([image])
        assert argv[1] == "run"
        return json.dumps(run)

    monkeypatch.setattr(subprocess, "check_output", invoke)
    monkeypatch.setattr(
        sys, "argv", ["baseline", "test", str(destination), "--reference", str(bad)]
    )
    with pytest.raises(ValueError):
        BASE["main"]()
    assert not (destination / "manifest.json").exists()
    assert (destination / "run-2.json").exists()


def test_batch_uses_byte_lengths_and_rejects_truncation(monkeypatch):
    import hashlib
    import subprocess

    data = "中文\n".encode()
    raw = b"hash blob 7\n" + data + b"\nhash blob 0\n\n"
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: raw)
    assert BASE["source_hashes"](["one", "two"]) == {
        "one": hashlib.sha256(data).hexdigest(),
        "two": hashlib.sha256(b"").hexdigest(),
    }
    raw = raw[:-1]
    with pytest.raises(ValueError, match="truncated"):
        BASE["source_hashes"](["one", "two"])
