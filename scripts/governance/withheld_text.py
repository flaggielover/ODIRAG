"""Withhold, restore and verify committed evaluation files whose text is not cleared for release.

The registry (``data/evaluation/v2/legacy_phase_j/withheld.json``) lists each artifact: where
the original lived, its pinned sha256 and a commit that still holds it, the withheld file that
is committed instead, the fields withheld, and where the local texts file goes. Originals and
texts files are git-ignored; nothing this tool writes outside the withheld files is committed.

Restoring makes every historical tool work unchanged (legacy import, audits, the Phase 2
candidate builders), because the original file is reproduced byte for byte and hash-checked.

Restoring is never automatic. No CI job, setup step, test or other tool calls it, and it needs
``--authorized-local-use``: the person running it states that the project owner has authorised
local use of the unreleased text. The restored files stay local (git-ignored). Publishing them
needs the release preconditions in ``docs/governance/DATA_GOVERNANCE.md`` (redistribution basis,
legal review and privacy review), none of which this flag stands for.

Usage (repository root)::

    # bring the originals back from git history (needs the commit, e.g. a full clone)
    PYTHONPATH=backend python scripts/governance/withheld_text.py restore --from-git \
        --authorized-local-use
    # or from local texts files previously written with --write-texts
    PYTHONPATH=backend python scripts/governance/withheld_text.py restore --authorized-local-use
    # check the committed withheld files, and the originals if present
    PYTHONPATH=backend python scripts/governance/withheld_text.py verify
    # regenerate the withheld files from local originals (owner-side)
    PYTHONPATH=backend python scripts/governance/withheld_text.py withhold --write-texts
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from app.benchmark.withheld import (
    WithheldArtifact,
    WithheldTextError,
    load_registry,
    sha256_text,
    texts_from_jsonl,
    texts_to_jsonl,
    withheld_values,
)

REPO = Path(__file__).resolve().parents[2]
REGISTRY = REPO / "data/evaluation/v2/legacy_phase_j/withheld.json"


def _read(path: str) -> str:
    return (REPO / path).read_text(encoding="utf-8")


def _write(path: str, text: str) -> None:
    target = REPO / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="")


def _from_git(artifact: WithheldArtifact, rev: str | None) -> str:
    spec = f"{rev or artifact.original_commit}:{artifact.original_path}"
    try:
        raw = subprocess.run(
            ["git", "-C", str(REPO), "show", spec], check=True, capture_output=True
        ).stdout
    except subprocess.CalledProcessError as error:
        raise WithheldTextError(
            f"{artifact.name}: {spec} is not available in this clone "
            "(a shallow clone, or history no longer holds it); use local texts instead"
        ) from error
    return raw.decode("utf-8")


def restore(artifacts: list[WithheldArtifact], args: argparse.Namespace) -> int:
    for artifact in artifacts:
        if args.from_git is not None:
            original = _from_git(artifact, args.from_git or None)
            withheld_raw, texts = artifact.withhold(original)
            if withheld_raw != _read(artifact.withheld_path):
                raise WithheldTextError(f"{artifact.name}: committed withheld file is stale")
            if args.write_texts:
                _write(artifact.texts_path, texts_to_jsonl(texts))
        else:
            texts = texts_from_jsonl(_read(artifact.texts_path))
            original = artifact.restore(_read(artifact.withheld_path), texts)
        _write(artifact.original_path, original)
        print(f"{artifact.name}: restored {artifact.original_path} (sha256 verified)")
    return 0


def withhold(artifacts: list[WithheldArtifact], args: argparse.Namespace) -> int:
    for artifact in artifacts:
        withheld_raw, texts = artifact.withhold(_read(artifact.original_path))
        _write(artifact.withheld_path, withheld_raw)
        if args.write_texts:
            _write(artifact.texts_path, texts_to_jsonl(texts))
        print(
            f"{artifact.name}: {len(texts)} values withheld, "
            f"withheld file sha256 {sha256_text(withheld_raw)}"
        )
    return 0


def verify(artifacts: list[WithheldArtifact], _: argparse.Namespace) -> int:
    report = []
    for artifact in artifacts:
        withheld_raw = _read(artifact.withheld_path)
        row: dict[str, object] = {
            "name": artifact.name,
            "withheld_sha256_ok": sha256_text(withheld_raw) == artifact.withheld_sha256,
            "placeholders": withheld_values(withheld_raw),
            "values_withheld": artifact.values_withheld,
        }
        original = REPO / artifact.original_path
        if original.exists():
            raw = original.read_text(encoding="utf-8")
            row["original_sha256_ok"] = sha256_text(raw) == artifact.original_sha256
            if row["original_sha256_ok"]:
                row["withholds_to_committed_file"] = artifact.withhold(raw)[0] == withheld_raw
        else:
            row["original_present"] = False
        report.append(row)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    failed = any(
        value is False for row in report for key, value in row.items() if key != "original_present"
    ) or any(row["placeholders"] != row["values_withheld"] for row in report)
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rest = sub.add_parser("restore", help="write the originals back to their paths")
    rest.add_argument(
        "--from-git",
        nargs="?",
        const="",
        default=None,
        help="read the originals from git (default: the registry's commit)",
    )
    rest.add_argument("--write-texts", action="store_true", help="also write the texts files")
    rest.add_argument(
        "--authorized-local-use",
        action="store_true",
        help="required: the owner has authorised local use of the unreleased text",
    )
    held = sub.add_parser("withhold", help="regenerate the withheld files from local originals")
    held.add_argument("--write-texts", action="store_true")
    sub.add_parser("verify", help="check withheld files and any local originals")
    parser.add_argument("--only", action="append", help="limit to these artifact names")
    args = parser.parse_args(argv)
    if args.command == "restore" and not args.authorized_local_use:
        parser.error(
            "restore needs --authorized-local-use: the restored text has no confirmed "
            "redistribution basis and stays local (docs/governance/DATA_GOVERNANCE.md)"
        )
    artifacts = load_registry(REGISTRY.read_text(encoding="utf-8"))
    if args.only:
        artifacts = [artifact for artifact in artifacts if artifact.name in set(args.only)]
    command = {"restore": restore, "withhold": withhold, "verify": verify}[args.command]
    try:
        return command(artifacts, args)
    except WithheldTextError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
