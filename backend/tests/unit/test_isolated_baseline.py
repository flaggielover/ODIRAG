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


@pytest.fixture
def replay(tmp_path, monkeypatch):
    import subprocess
    import sys

    reference = json.loads(REFERENCE.read_text())
    image = {
        "Id": reference["image"],
        "Config": {
            "Env": ["ODIRAG_SOURCE_REVISION=" + reference["revision"]],
            "Labels": {"org.opencontainers.image.revision": reference["revision"]},
        },
    }
    script = tmp_path / "runner.py"
    script.write_bytes(b"# replay\r\n")
    monkeypatch.setitem(BASE["main"].__globals__, "__file__", str(script))
    output = tmp_path / "out"
    argv = ["baseline", "mutable-tag", str(output)]
    monkeypatch.setattr(sys, "argv", argv)
    calls = []

    def invoke(command, **kwargs):
        if command[0] == "git":
            return "" if kwargs.get("text") else b""
        if command[1] == "image":
            return json.dumps([image])
        assert command[1] == "run"
        calls.append(command)
        metrics = {"p50_latency_ms": 1, "p95_latency_ms": 2}
        variant = {"metrics": metrics, "cases": []}
        experiment = dict(baseline=variant, candidate=variant, has_regression=False)
        return json.dumps({"fixed": {}, "experiment": experiment})

    monkeypatch.setattr(subprocess, "check_output", invoke)
    return image, calls, script, output, argv


def test_each_container_uses_a_pinned_image_and_the_hashed_script(replay):
    import hashlib

    image, calls, _, output, _ = replay
    BASE["main"]()
    manifest = json.loads((output / "manifest.json").read_text())
    assert len(calls) == 2
    for command in calls:
        assert {
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--user=10001:10001",
            "--security-opt=no-new-privileges",
        } <= set(command)
        assert command[-4:-2] == [image["Id"], "-c"]
        assert command[-1] == "inside"
        assert hashlib.sha256(command[-2].encode()).hexdigest() == manifest["runner_sha256"]


def test_runner_drift_without_reference_cannot_publish(replay, monkeypatch):
    import subprocess

    _, calls, script, output, _ = replay
    invoke = subprocess.check_output

    def change_during_replay(command, **kwargs):
        result = invoke(command, **kwargs)
        if len(calls) == 1:
            script.write_text("# changed")
        return result

    monkeypatch.setattr(subprocess, "check_output", change_during_replay)
    with pytest.raises(ValueError, match="runner changed"):
        BASE["main"]()
    assert not (output / "manifest.json").exists()


@pytest.mark.parametrize("mismatch", ["image", "revision", "environment"])
def test_reject_unverified_image_before_running(replay, mismatch):
    image, calls, _, output, argv = replay
    if mismatch == "image":
        argv.extend(["--reference", str(REFERENCE)])
        image["Id"] = "different"
    elif mismatch == "revision":
        image["Config"]["Labels"]["org.opencontainers.image.revision"] = "wrong"
    else:
        image["Config"]["Env"].append("odirag_environment=production")
    with pytest.raises(ValueError):
        BASE["main"]()
    assert not calls and not output.exists()


def test_container_checks_file_bytes(tmp_path):
    import hashlib

    path = tmp_path / "source"
    path.write_bytes(b"original")
    files = {path: hashlib.sha256(path.read_bytes()).hexdigest()}
    BASE["verify_sources"](files)
    path.write_bytes(b"modified")
    with pytest.raises(ValueError, match="image mismatch"):
        BASE["verify_sources"](files)


@pytest.mark.parametrize("key", BASE["SETTINGS"])
def test_container_checks_each_effective_setting(key):
    from types import SimpleNamespace

    values = BASE["SETTINGS"] | {"answer_shadow_verifiers": []}
    BASE["verify_settings"](SimpleNamespace(**values))
    with pytest.raises(ValueError, match=key):
        BASE["verify_settings"](SimpleNamespace(**(values | {key: "drift"})))


@pytest.mark.parametrize("passed", [395, 397])
def test_container_requires_exact_fixed_count(monkeypatch, passed):
    import subprocess

    def score(command):
        return json.dumps({"summary": {"total": {"passed": passed}}})

    monkeypatch.setattr(subprocess, "check_output", score)
    with pytest.raises(ValueError, match="fixed regression"):
        BASE["fixed_scores"](["suite"])


@pytest.mark.parametrize("fault", ["image mismatch", "effective setting", "fixed regression"])
def test_inside_stops_before_experiment(tmp_path, monkeypatch, fault):
    import io
    import os
    import subprocess
    import sys
    from types import SimpleNamespace

    from app import config

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "chdir", lambda _: None)
    monkeypatch.setattr(os, "getuid", lambda: 10001)
    Path("source").write_bytes(b"changed")
    files = {"source": "invalid"} if fault == "image mismatch" else {}
    data = {"inputs": {}, "files": files, "suites": ["suite"]}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(data)))
    values = BASE["SETTINGS"] | {"answer_shadow_verifiers": []}
    if fault == "effective setting":
        values["untrusted_content_mode"] = "observe"
    monkeypatch.setattr(config, "Settings", lambda **kw: SimpleNamespace(**values))
    score = json.dumps({"summary": {"total": {"passed": 395}}})
    monkeypatch.setattr(subprocess, "check_output", lambda _: score)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("ran experiment"))
    with pytest.raises(ValueError, match=fault):
        BASE["inside"]()


def test_replay_record_matches_executed_script_and_scores():
    import hashlib

    replay = json.loads(REFERENCE.with_name("wp0_replay.json").read_text())
    manifest = replay["manifest"]
    script = ROOT / "scripts/dev/isolated_baseline.py"
    assert hashlib.sha256(script.read_bytes()).hexdigest() == manifest["runner_sha256"]
    assert BASE["digest"](replay["result_inputs"]) == manifest["result_hash"]
    original = json.loads(REFERENCE.read_text())
    for key in ("revision", "source_hash", "config_hash", "corpus_generation", "result_hash"):
        assert manifest[key] == original[key]


@pytest.mark.parametrize("uid,env_file", [(0, None), (10001, ".env"), (10001, "backend/.env")])
def test_inside_rejects_unexpected_environment_before_scoring(tmp_path, monkeypatch, uid, env_file):
    import io
    import os
    import sys

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "chdir", lambda _: None)
    monkeypatch.setattr(os, "getuid", lambda: uid)
    if env_file:
        path = Path(env_file)
        path.parent.mkdir(exist_ok=True)
        path.touch()
    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps({"inputs": {}, "files": {}, "suites": []}))
    )
    monkeypatch.setitem(
        BASE["inside"].__globals__, "fixed_scores", lambda _: pytest.fail("ran scoring")
    )
    with pytest.raises(ValueError, match="unexpected baseline environment"):
        BASE["inside"]()
