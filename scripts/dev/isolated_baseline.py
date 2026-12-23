"""Rebuild the frozen public baseline in two disposable, disconnected containers."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

REVISION = "fab6325940570ae47ec3043e5a374ef3f6147010"
DEMO = "data/evaluation/demo_benchmark.yaml"
CONFIG = "data/experiments/chunk_600_vs_800.yaml"
SUITES = ("dev_v1", "codex_a", "dev_r2", "codex_b", "dev_r3", "dev_r4")
LATENCY = ("p50_latency_ms", "p95_latency_ms")
ROOT = Path(__file__).resolve().parents[2] if "__file__" in globals() else Path.cwd()


SETTINGS = {
    "environment": "test",
    "embedding_provider": "deterministic",
    "embedding_cache_provider": "memory",
    "vector_store_provider": "memory",
    "rerank_provider": "deterministic",
    "answer_provider": "extractive",
    "untrusted_content_mode": "off",
    "answer_shadow_verifiers": "[]",
}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def frozen(path):
    return subprocess.check_output(
        ["git", "show", f"{REVISION}:{path}"], cwd=ROOT
    ).decode()


def source_hashes(names):
    # Read all frozen blobs from one Git process, not from the working tree.
    spec = "".join(f"{REVISION}:{name}\n" for name in names)
    stream = io.BytesIO(
        subprocess.check_output(
            ["git", "cat-file", "--batch"], input=spec.encode(), cwd=ROOT
        )
    )
    files = {}
    for path in names:
        _, kind, size = stream.readline().split()
        if kind != b"blob":
            raise ValueError("expected a frozen blob")
        content = stream.read(int(size))
        if len(content) != int(size) or stream.read(1) != b"\n":
            raise ValueError("truncated frozen blob")
        files[path] = hashlib.sha256(content).hexdigest()
    return files


def outcomes(report):
    return {
        key: {
            "metrics": {
                k: v for k, v in report[key]["metrics"].items() if k not in LATENCY
            },
            "cases": report[key]["cases"],
        }
        for key in ("baseline", "candidate")
    }


def verify_sources(files):
    for path, expected in files.items():
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != expected:
            raise ValueError(f"image mismatch: {path}")


def verify_settings(config):
    for key, expected in SETTINGS.items():
        actual = getattr(config, key)
        if isinstance(actual, list):
            actual = json.dumps(actual)
        if actual != expected:
            raise ValueError(f"effective setting differs: {key}")
    if config.untrusted_content_mode != "off" or config.answer_shadow_verifiers:
        raise ValueError("baseline capability enabled")


def fixed_scores(suites):
    scores = {}
    for path in suites:
        raw = subprocess.check_output(
            [sys.executable, "scripts/eval/policy_semantics_score.py", path, "--json"]
        )
        scores[path] = json.loads(raw)["summary"]["total"]
    if sum(s["passed"] for s in scores.values()) != 396:
        raise ValueError("fixed regression changed")
    return scores


def inside():
    data = json.load(sys.stdin)
    os.chdir("/app")
    for path, content in data["inputs"].items():
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
    verify_sources(data["files"])
    from app.config import Settings

    if os.getuid() != 10001 or Path("backend/.env").exists() or Path(".env").exists():
        raise ValueError("unexpected baseline environment")
    verify_settings(Settings(_env_file=None))
    scores = fixed_scores(data["suites"])
    subprocess.run(
        [
            sys.executable,
            "scripts/run_experiment.py",
            "--config",
            CONFIG,
            "--output-directory",
            "/app/data/results",
        ],
        check=True,
        stdout=sys.stderr,
    )
    report = json.loads(Path("data/results/experiment.json").read_text())
    print(json.dumps({"fixed": scores, "experiment": report}, allow_nan=False))


def compare(runs):
    first, second = runs
    if first["fixed"] != second["fixed"] or outcomes(first["experiment"]) != outcomes(
        second["experiment"]
    ):
        raise ValueError("non-timing results differ")
    return digest([first["fixed"], outcomes(first["experiment"])])


def verify(manifest, reference):
    for record in (manifest, reference):
        if digest(record["configuration"]) != record["config_hash"]:
            raise ValueError("config_hash does not match configuration snapshot")
    for key in (
        "revision",
        "image",
        "config_hash",
        "source_hash",
        "corpus_generation",
        "result_hash",
        "runner_sha256",
    ):
        if manifest[key] != reference[key]:
            raise ValueError(f"baseline differs: {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--reference", type=Path, help="require exact identity with a prior run"
    )
    parser.add_argument("image")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    docker = os.getenv("BASELINE_DOCKER", "docker")
    info = json.loads(
        subprocess.check_output([docker, "image", "inspect", args.image])
    )[0]
    if info["Config"]["Labels"]["org.opencontainers.image.revision"] != REVISION:
        raise ValueError("unexpected image revision")
    reference = json.loads(args.reference.read_text()) if args.reference else None
    if reference is not None and reference["image"] != info["Id"]:
        raise ValueError("unexpected image digest before replay")
    suites = [
        f"data/evaluation/v2/policy_intelligence/pi2_semantic_{k}.jsonl" for k in SUITES
    ]
    inputs = {p: frozen(p) for p in [DEMO, CONFIG, *suites]}
    names = subprocess.check_output(
        [
            "git",
            "ls-tree",
            "-r",
            "--name-only",
            REVISION,
            "--",
            "backend/app",
            "config",
            "backend/requirements.lock",
            "scripts/run_experiment.py",
            "scripts/eval/policy_semantics_score.py",
        ],
        cwd=ROOT,
        text=True,
    ).splitlines()
    files = source_hashes(names)
    payload = json.dumps(dict(inputs=inputs, suites=suites, files=files))
    if any(
        k.split("=")[0].upper().startswith("ODIRAG_")
        and not k.startswith("ODIRAG_SOURCE_REVISION=")
        for k in info["Config"]["Env"]
    ):
        raise ValueError("unexpected baked-in ODIRAG configuration")
    args.output.mkdir(parents=True, exist_ok=False)
    runner = Path(__file__)
    source = runner.read_bytes()
    script = source.decode("utf-8")
    settings = SETTINGS
    env = [
        part
        for key, value in settings.items()
        for part in ("-e", f"ODIRAG_{key.upper()}={value}")
    ]
    runs = []
    for i in (1, 2):
        raw = subprocess.check_output(
            [
                docker,
                "run",
                "--rm",
                "-i",
                "--network=none",
                "--user=10001:10001",
                "--tmpfs=/app/backend/.test-data:rw,nosuid,nodev,noexec,size=128m,uid=10001,gid=10001",
                "--cap-drop=ALL",
                "--no-healthcheck",
                "--security-opt=no-new-privileges",
                "--entrypoint=python",
                *env,
                info["Id"],
                "-c",
                script,
                "inside",
            ],
            input=payload,
            text=True,
            timeout=240,
        )
        (args.output / f"run-{i}.json").write_text(raw)
        runs.append(json.loads(raw))
    snapshot = {
        "settings": settings,
        "experiment": inputs[CONFIG],
        "config_files": {k: v for k, v in files.items() if k.startswith("config/")},
    }
    manifest = {
        "revision": REVISION,
        "image": info["Id"],
        "configuration": snapshot,
        "config_hash": digest(snapshot),
        "corpus_generation": digest(inputs),
        "source_hash": digest(files),
        "result_hash": compare(runs),
        "runner_sha256": hashlib.sha256(source).hexdigest(),
        "latency_ms": [
            {
                k: [r["experiment"][k]["metrics"][m] for m in LATENCY]
                for k in ("baseline", "candidate")
            }
            for r in runs
        ],
        "regression_flags": [r["experiment"]["has_regression"] for r in runs],
    }
    if reference is not None:
        verify(manifest, reference)
    if runner.read_bytes() != source:
        raise ValueError("runner changed during replay")
    temporary = args.output / "manifest.tmp"
    temporary.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    temporary.replace(args.output / "manifest.json")


if __name__ == "__main__":
    inside() if "__file__" not in globals() else main()
