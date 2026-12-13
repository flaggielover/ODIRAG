#!/usr/bin/env python3
"""Collect repository statistics for the ODIRAG whitepaper.

Every number in data/repo_stats.json is produced by this script from a clean
`git archive` export of one commit, using cloc (lines of code) and git
(history). Nothing is estimated.

Usage (from the repository root):

    python docs/whitepaper/tools/collect_stats.py --commit 883016d \
        --out docs/whitepaper/data/repo_stats.json

Requires: git, cloc (>= 1.90) on PATH.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

# Category -> (paths relative to the export root, optional cloc extra args).
# Categories are disjoint; anything not listed is counted under "other".
CATEGORIES: dict[str, dict] = {
    "backend_application": {
        "label": "Backend application (Python)",
        "paths": ["backend/app"],
        "exclude_dirs": [],
    },
    "backend_migrations": {
        "label": "Database migrations (Alembic)",
        "paths": ["backend/alembic"],
        "exclude_dirs": [],
    },
    "backend_tests": {
        "label": "Backend tests (pytest)",
        "paths": ["backend/tests"],
        "exclude_dirs": [],
    },
    "frontend_application": {
        "label": "Frontend application (Vue / TypeScript / CSS)",
        "paths": ["frontend/src"],
        "not_match_f": r"\.spec\.ts$",
        "exclude_dirs": [],
    },
    "frontend_unit_tests": {
        "label": "Frontend unit tests (Vitest)",
        "paths": ["frontend/src"],
        "match_f": r"\.spec\.ts$",
        "exclude_dirs": [],
    },
    "frontend_e2e_tests": {
        "label": "Frontend end-to-end tests (Playwright)",
        "paths": ["frontend/e2e"],
        "exclude_dirs": [],
    },
    "engineering_scripts": {
        "label": "Engineering scripts (eval, perf, governance, ops)",
        "paths": ["scripts"],
        "exclude_dirs": [],
    },
    "deployment_and_ops": {
        "label": "Deployment, release and monitoring",
        "paths": ["deploy", "deployment", "Dockerfile.backend", "Dockerfile.frontend",
                  "docker-compose.yml", "Makefile", ".github"],
        "exclude_dirs": [],
    },
    "configuration": {
        "label": "Runtime configuration (crawler, prompts, chunking)",
        "paths": ["config"],
        "exclude_dirs": [],
    },
    "data_files": {
        "label": "Data files (benchmarks, fixtures, results)",
        "paths": ["data"],
        "exclude_dirs": [],
    },
    "documentation": {
        "label": "Documentation (Markdown and result files)",
        "paths": ["docs", "runbooks"],
        "root_markdown": True,
        "exclude_dirs": ["whitepaper"],
    },
}


def run(cmd: list[str], cwd: Path | None = None) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def cloc_json(root: Path, paths: list[str], spec: dict) -> dict:
    existing = [p for p in paths if (root / p).exists()]
    if spec.get("root_markdown"):
        existing += [p.name for p in root.glob("*.md")]
    if not existing:
        return {}
    cmd = ["cloc", "--json", "--quiet", "--skip-uniqueness"]
    if spec.get("match_f"):
        cmd.append(f"--match-f={spec['match_f']}")
    if spec.get("not_match_f"):
        cmd.append(f"--not-match-f={spec['not_match_f']}")
    if spec.get("exclude_dirs"):
        cmd.append("--exclude-dir=" + ",".join(spec["exclude_dirs"]))
    cmd += existing
    out = run(cmd, cwd=root)
    data = json.loads(out) if out.strip() else {}
    data.pop("header", None)
    return data


def summarise(data: dict) -> dict:
    total = data.get("SUM", {"nFiles": 0, "blank": 0, "comment": 0, "code": 0})
    languages = {
        lang: {k: v[k] for k in ("nFiles", "blank", "comment", "code")}
        for lang, v in data.items()
        if lang != "SUM"
    }
    return {
        "files": total["nFiles"],
        "code": total["code"],
        "comment": total["comment"],
        "blank": total["blank"],
        "languages": dict(sorted(languages.items(), key=lambda kv: -kv[1]["code"])),
    }


def git_history(repo: Path, commit: str) -> dict:
    def count(*args: str) -> int:
        return int(run(["git", "rev-list", "--count", *args], cwd=repo).strip())

    pre_v2 = "d85b954"  # master before ODIRAG 2.0 (merge of PR #3, 2026-08-17)
    merges = [
        ("e3bac84", 5, "ODIRAG 2.0 Foundation"),
        ("77c3a4f", 10, "Data governance"),
        ("1b1af4e", 6, "Phase 2 - Benchmark V2"),
        ("7f43da1", 7, "Phase 3 - Claim-level semantic verification"),
        ("ad79ee5", 8, "Phase 4 - Adaptive retrieval"),
        ("883016d", 9, "Phase 5 - Policy intelligence"),
    ]
    per_pr = []
    for sha, pr, title in merges:
        n = count("--no-merges", f"{sha}^1..{sha}^2")
        date = run(["git", "log", "-1", "--format=%cs", sha], cwd=repo).strip()
        per_pr.append({"merge": sha, "pr": pr, "title": title, "commits": n, "merged": date})
    monthly = run(
        ["git", "log", "--no-merges", "--format=%ad", "--date=format:%Y-%m", commit], cwd=repo
    ).split()
    by_month: dict[str, int] = {}
    for m in monthly:
        by_month[m] = by_month.get(m, 0) + 1
    return {
        "commit": run(["git", "rev-parse", commit], cwd=repo).strip(),
        "all_commits": count(commit),
        "non_merge_commits": count("--no-merges", commit),
        "first_commit_date": run(
            ["git", "log", "--reverse", "--format=%cs", commit], cwd=repo
        ).split()[0],
        "odirag2": {
            "range": f"{pre_v2}..{commit}",
            "non_merge_commits": count("--no-merges", f"{pre_v2}..{commit}"),
            "merge_commits": count("--merges", f"{pre_v2}..{commit}"),
            "per_pr": per_pr,
        },
        "non_merge_commits_by_month": dict(sorted(by_month.items())),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    if not shutil.which("cloc"):
        print("cloc not found on PATH", file=sys.stderr)
        return 2
    repo = Path(args.repo).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        tar_path = Path(tmp) / "src.tar"
        run(["git", "archive", args.commit, "-o", str(tar_path)], cwd=repo)
        root = Path(tmp) / "src"
        root.mkdir()
        with tarfile.open(tar_path) as tf:
            tf.extractall(root, filter="data")
        cloc_version = run(["cloc", "--version"]).strip()
        categories = {}
        for key, spec in CATEGORIES.items():
            categories[key] = {"label": spec["label"], **summarise(
                cloc_json(root, spec["paths"], spec))}
        overall = summarise(cloc_json(root, ["."], {"exclude_dirs": ["whitepaper"]}))
        tests = {
            "backend_test_files": len(list((root / "backend/tests").rglob("test_*.py"))),
            "frontend_unit_spec_files": len(list((root / "frontend/src").rglob("*.spec.ts"))),
            "frontend_e2e_spec_files": len(list((root / "frontend/e2e").glob("*.spec.ts"))),
            "vue_components": len(list((root / "frontend/src").rglob("*.vue"))),
            "alembic_migrations": len(list((root / "backend/alembic/versions").glob("0*.py"))),
        }
    result = {
        "generator": "docs/whitepaper/tools/collect_stats.py",
        "tool": f"cloc {cloc_version}",
        "method": "git archive of the commit, then cloc per category; blank, comment and "
        "code lines as classified by cloc. JSON/Markdown are reported separately as data and "
        "documentation, not as code.",
        "overall": overall,
        "categories": categories,
        "counts": tests,
        "git": git_history(repo, args.commit),
    }
    Path(args.out).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
