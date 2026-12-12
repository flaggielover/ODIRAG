"""Withhold, restore and verify committed evaluation files whose text is not cleared for release.

The registry (``data/evaluation/v2/legacy_phase_j/withheld.json``) lists each artifact: where
the original lived, its pinned sha256 and a commit that still holds it, the withheld file that
is committed instead, the fields withheld, and where the local texts file goes. Originals and
texts files are git-ignored; nothing this tool writes outside the withheld files is committed.

Restoring makes every historical tool work unchanged (legacy import, audits, the Phase 2
candidate builders), because the original file is reproduced byte for byte and hash-checked.

Restoring is never automatic. No CI job, setup step, release task, test or other tool calls
it. Every command that reads or writes unreleased text needs ``--authorized-local-use``: the
person running it states that the project owner has authorised local use of the text. The flag
records that statement only; it is not a legal clearance, and publishing the text needs the
release preconditions in ``docs/governance/DATA_GOVERNANCE.md`` (redistribution basis, legal
review, privacy review), none of which it stands for.

Two separate operations (DG-R):

* ``restore`` (the routine path) takes the texts only from an explicit local input,
  ``--texts-dir DIR``, which holds the texts files the owner keeps outside the repository.
  It never reads git history and never downloads anything.
* ``archive-extract`` (a separate, controlled archive operation) writes those texts files from
  the pinned commit in the LOCAL git object store. It needs the full commit id that the
  registry pins (no default), refuses to run under CI (``CI`` or ``GITHUB_ACTIONS`` present,
  whatever the value), runs git with every transport disallowed and lazy fetching off, reads
  and checks every artifact before writing any, and writes only the texts files, never the
  originals. ``restore --from-git`` no longer exists. The conditions live in one guard,
  ``app.benchmark.withheld.require_archive_extract_allowed``, which ``archive_extract`` itself
  runs, so a direct Python call is held to the same rules as the CLI (round 6). Only
  artifacts of the trusted registry are accepted: the reviewed version pinned by
  ``TRUSTED_REGISTRY`` (commit, blob id, sha256), read from the local object store;
  archive-extract refuses while the working-tree registry differs from it (round 7).

Usage (repository root)::

    # archive operation, once, owner side, on a full local clone:
    PYTHONPATH=backend python scripts/governance/withheld_text.py archive-extract \
        --commit e3bac841830b1ab25c6fa7fbbdbdc3e0b325efe2 --texts-dir ~/odirag-withheld \
        --authorized-local-use
    # routine restore from the explicit local texts:
    PYTHONPATH=backend python scripts/governance/withheld_text.py restore \
        --texts-dir ~/odirag-withheld --authorized-local-use
    # check the committed withheld files, and the originals if present
    PYTHONPATH=backend python scripts/governance/withheld_text.py verify
    # regenerate the withheld files from local originals (owner-side)
    PYTHONPATH=backend python scripts/governance/withheld_text.py withhold --write-texts \
        --authorized-local-use
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from app.benchmark.withheld import (
    GIT_LOCAL_ONLY_CONFIG,
    TRUSTED_REGISTRY,
    WithheldArtifact,
    WithheldTextError,
    automation_markers,
    git_local_env,
    load_registry,
    require_archive_extract_allowed,
    require_authorized_local_use,
    sha256_text,
    texts_from_jsonl,
    texts_to_jsonl,
    trusted_registry_entries,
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


def _texts_file(artifact: WithheldArtifact, texts_dir: Path) -> Path:
    return texts_dir / Path(artifact.texts_path).name


def _git_local(*args: str) -> bytes:
    """Run git against the local object store only (no lazy fetch, no transport)."""

    return subprocess.run(
        ["git", *GIT_LOCAL_ONLY_CONFIG, "-C", str(REPO), *args],
        check=True,
        capture_output=True,
        env=git_local_env(os.environ),
    ).stdout


def trusted_registry() -> list[WithheldArtifact]:
    """The registry entries archive-extract may use, from the trusted anchor (round 7).

    ``TRUSTED_REGISTRY.commit:path`` must name the anchored blob in the local
    object store, the blob must hash to the anchored id and sha256, and the
    working-tree registry must be byte-identical to it. Nothing is fetched.
    """

    anchor = TRUSTED_REGISTRY
    try:
        resolved = _git_local("rev-parse", "--verify", "--quiet", f"{anchor.commit}:{anchor.path}")
        raw = _git_local("cat-file", "blob", anchor.blob)
    except subprocess.CalledProcessError as error:
        raise WithheldTextError(
            "trusted registry: the anchored commit or blob is not in the local object store "
            "(a shallow or partial clone, or a rewritten history); nothing is fetched"
        ) from error
    if resolved.decode().strip() != anchor.blob:
        raise WithheldTextError(
            f"trusted registry: {anchor.commit[:12]}:{anchor.path} is not the anchored blob"
        )
    entries = trusted_registry_entries(raw, anchor)
    worktree = REPO / anchor.path
    if worktree.is_symlink() or not worktree.is_file() or worktree.read_bytes() != raw:
        raise WithheldTextError(
            f"the working-tree registry {anchor.path} differs from the trusted registry; "
            "archive-extract refuses until the trusted-registry update procedure "
            "(docs/governance/DATA_GOVERNANCE.md section 14) has been completed"
        )
    return entries


def _from_local_history(artifact: WithheldArtifact, commit: str) -> str:
    spec = f"{commit}:{artifact.original_path}"
    try:
        raw = _git_local("cat-file", "blob", spec)
    except subprocess.CalledProcessError as error:
        raise WithheldTextError(
            f"{artifact.name}: {spec} is not in the local object store (a shallow or partial "
            "clone, or history no longer holds it); nothing is fetched"
        ) from error
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise WithheldTextError(f"{artifact.name}: {spec} is not UTF-8 text") from error


def archive_extract(
    artifacts: list[WithheldArtifact],
    *,
    commit: str,
    texts_dir: str | Path,
    authorized_local_use: bool,
) -> int:
    """Write the texts files of ``artifacts`` from the registered local commit.

    The guard runs first, inside this function, so a direct Python call is held
    to the same rules as the CLI. Every artifact is read and checked before any
    texts file is written: a refusal (missing blob, hash mismatch, stale
    withheld file) leaves no output behind. The environment checked is always
    the process environment and the artifacts must be entries of the trusted
    registry (:func:`trusted_registry`); there is no parameter to substitute
    either.
    """

    require_archive_extract_allowed(
        artifacts,
        commit=commit,
        authorized_local_use=authorized_local_use,
        environ=os.environ,
        registered=trusted_registry,
    )
    target_dir = Path(texts_dir).expanduser()
    extracted = []
    for artifact in artifacts:
        original = _from_local_history(artifact, commit)
        withheld_raw, texts = artifact.withhold(original)  # checks the pinned sha256
        if withheld_raw != _read(artifact.withheld_path):
            raise WithheldTextError(f"{artifact.name}: committed withheld file is stale")
        extracted.append((artifact, texts))
    for artifact, texts in extracted:
        target = _texts_file(artifact, target_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(texts_to_jsonl(texts), encoding="utf-8", newline="")
        print(f"{artifact.name}: wrote {len(texts)} texts to {target} (originals not written)")
    return 0


def restore(
    artifacts: list[WithheldArtifact],
    *,
    texts_dir: str | Path,
    authorized_local_use: bool,
) -> int:
    require_authorized_local_use(authorized_local_use, operation="restore")
    source_dir = Path(texts_dir).expanduser()
    for artifact in artifacts:
        source = _texts_file(artifact, source_dir)
        if not source.is_file():
            raise WithheldTextError(f"{artifact.name}: no texts file {source}")
        texts = texts_from_jsonl(source.read_text(encoding="utf-8"))
        original = artifact.restore(_read(artifact.withheld_path), texts)
        _write(artifact.original_path, original)
        print(f"{artifact.name}: restored {artifact.original_path} (sha256 verified)")
    return 0


def withhold(artifacts: list[WithheldArtifact], args: argparse.Namespace) -> int:
    # Writing the texts files writes unreleased text: the same statement as restore.
    if args.write_texts:
        require_authorized_local_use(
            getattr(args, "authorized_local_use", False), operation="withhold --write-texts"
        )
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


AUTHORISATION = (
    "the owner has authorised local use of the unreleased text (records that statement only; "
    "not a legal clearance)"
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    rest = sub.add_parser(
        "restore",
        help="write the originals back from an explicit local texts directory",
    )
    rest.add_argument(
        "--texts-dir",
        required=True,
        help="directory holding the local texts files (an explicit local input)",
    )
    rest.add_argument("--from-git", nargs="?", const="", default=None, help=argparse.SUPPRESS)
    rest.add_argument("--authorized-local-use", action="store_true", help=AUTHORISATION)
    archive = sub.add_parser(
        "archive-extract",
        help="controlled archive operation: write the texts files from the pinned local commit",
    )
    archive.add_argument("--commit", required=True, help="the full commit id the registry pins")
    archive.add_argument("--texts-dir", required=True, help="where to write the texts files")
    archive.add_argument("--authorized-local-use", action="store_true", help=AUTHORISATION)
    held = sub.add_parser("withhold", help="regenerate the withheld files from local originals")
    held.add_argument("--write-texts", action="store_true")
    held.add_argument("--authorized-local-use", action="store_true", help=AUTHORISATION)
    sub.add_parser("verify", help="check withheld files and any local originals")
    parser.add_argument("--only", action="append", help="limit to these artifact names")
    args = parser.parse_args(argv)
    if args.command == "restore" and args.from_git is not None:
        parser.error(
            "restore --from-git was removed: routine restores read only an explicit local "
            "--texts-dir; reading git history is the separate archive-extract operation"
        )
    if args.command == "withhold" and args.write_texts and not args.authorized_local_use:
        parser.error(
            "withhold --write-texts needs --authorized-local-use: the texts files hold the "
            "unreleased text (docs/governance/DATA_GOVERNANCE.md)"
        )
    if args.command in {"restore", "archive-extract"} and not args.authorized_local_use:
        parser.error(
            f"{args.command} needs --authorized-local-use: the text has no confirmed "
            "redistribution basis and stays local (docs/governance/DATA_GOVERNANCE.md)"
        )
    if args.command == "archive-extract" and automation_markers(os.environ):
        parser.error(
            "archive-extract never runs under CI or release automation "
            f"({', '.join(automation_markers(os.environ))} is set)"
        )
    try:
        artifacts = load_registry(REGISTRY.read_text(encoding="utf-8"))
        if args.only:
            artifacts = [artifact for artifact in artifacts if artifact.name in set(args.only)]
        if args.command == "restore":
            return restore(
                artifacts,
                texts_dir=args.texts_dir,
                authorized_local_use=args.authorized_local_use,
            )
        if args.command == "archive-extract":
            # archive_extract checks every condition again itself.
            return archive_extract(
                artifacts,
                commit=args.commit,
                texts_dir=args.texts_dir,
                authorized_local_use=args.authorized_local_use,
            )
        command = {"withhold": withhold, "verify": verify}[args.command]
        return command(artifacts, args)
    except WithheldTextError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
