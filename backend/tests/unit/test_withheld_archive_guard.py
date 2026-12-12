"""Round 6 (PR #10): the archive-extract guard is one invariant for the CLI and
every direct Python call.

``archive_extract`` runs ``require_archive_extract_allowed`` itself, before any
git call, read of original text or write. These tests use synthetic text and
temporary git repositories only; nothing real is extracted or restored.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.benchmark.withheld import (
    AUTOMATION_ENV_VARS,
    GIT_LOCAL_ONLY_CONFIG,
    GIT_LOCAL_ONLY_ENV,
    RegistryAnchor,
    WithheldArtifact,
    WithheldTextError,
    automation_markers,
    load_registry,
    require_archive_extract_allowed,
    sha256_text,
    withhold,
)

REPO = Path(__file__).resolve().parents[3]
SAMPLE = (
    '{"cases": [{"id": "a", "expected_answer": "合成答案一"},'
    ' {"id": "b", "expected_answer": "合成答案二"}]}\n'
)


def _tool() -> ModuleType:
    path = REPO / "scripts/governance/withheld_text.py"
    spec = importlib.util.spec_from_file_location("withheld_text_r6", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path) -> str:
    _git(repo, "init", "-q")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "s")
    return _git(repo, "rev-parse", "HEAD")


def _registry(repo: Path, commit: str, names: list[str]) -> Path:
    rows = []
    for name in names:
        held, texts = withhold(SAMPLE, ["expected_answer"])
        (repo / f"data/{name}.withheld.json").write_text(held, encoding="utf-8", newline="")
        rows.append(
            {
                "name": name,
                "original_path": f"data/{name}.json",
                "original_sha256": sha256_text(SAMPLE),
                "original_commit": commit,
                "withheld_path": f"data/{name}.withheld.json",
                "withheld_sha256": sha256_text(held),
                "texts_path": f"data/external/{name}.texts.jsonl",
                "fields": ["expected_answer"],
                "values_withheld": len(texts),
            }
        )
    registry = repo / "registry.json"
    registry.write_text(json.dumps({"artifacts": rows}), encoding="utf-8")
    return registry


def _trust(monkeypatch: pytest.MonkeyPatch, tool: ModuleType, repo: Path) -> RegistryAnchor:
    """Commit the registry (the reviewed version) and pin it as the trust anchor."""

    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "r")
    raw = (repo / "registry.json").read_bytes()
    anchor = RegistryAnchor(
        path="registry.json",
        commit=_git(repo, "rev-parse", "HEAD"),
        blob=_git(repo, "rev-parse", "HEAD:registry.json"),
        sha256=hashlib.sha256(raw).hexdigest(),
    )
    monkeypatch.setattr(tool, "TRUSTED_REGISTRY", anchor)
    return anchor


@pytest.fixture
def archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A synthetic repository whose pinned commit holds ``data/a.json``."""

    for variable in AUTOMATION_ENV_VARS:
        monkeypatch.delenv(variable, raising=False)
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")
    commit = _commit(repo)
    (repo / "data/a.json").unlink()
    registry = _registry(repo, commit, ["a"])
    tool = _tool()
    monkeypatch.setattr(tool, "REPO", repo)
    monkeypatch.setattr(tool, "REGISTRY", registry)
    anchor = _trust(monkeypatch, tool, repo)
    return {
        "tool": tool,
        "repo": repo,
        "commit": commit,
        "anchor": anchor,
        "registry": registry,
        "artifacts": load_registry(registry.read_text(encoding="utf-8")),
        "out": tmp_path / "texts",
    }


def _forbid_git_and_reads(monkeypatch: pytest.MonkeyPatch, tool: ModuleType) -> list[str]:
    """Fail on any git call; record any read of a file named like an original."""

    def no_git(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"git must not be called: {args}")

    monkeypatch.setattr(tool.subprocess, "run", no_git)
    reads: list[str] = []
    original = Path.read_text

    def spy(self: Path, *args: Any, **kwargs: Any) -> str:
        name = self.name
        if (
            name.endswith(".json")
            and not name.endswith(".withheld.json")
            and name != "registry.json"
        ):
            reads.append(str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy)
    return reads


def _watch_original_reads(monkeypatch: pytest.MonkeyPatch, tool: ModuleType) -> list[str]:
    """Allow git, but record every git call or file read that touches an original."""

    touched: list[str] = []
    real_run = subprocess.run

    def run(argv: list[str], **kwargs: Any) -> Any:
        if any(
            str(part).startswith(("data/", "HEAD:data/")) or ":data/" in str(part) for part in argv
        ):
            touched.append(" ".join(map(str, argv)))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(tool.subprocess, "run", run)
    original = Path.read_text

    def spy(self: Path, *args: Any, **kwargs: Any) -> str:
        name = self.name
        if name.endswith(".json") and name not in {"registry.json"} and ".withheld." not in name:
            touched.append(str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", spy)
    return touched


def _direct(archive: dict[str, Any], **overrides: Any) -> Any:
    kwargs = {
        "commit": archive["commit"],
        "texts_dir": archive["out"],
        "authorized_local_use": True,
    } | overrides
    return archive["tool"].archive_extract(archive["artifacts"], **kwargs)


def _cli(archive: dict[str, Any], *extra: str, commit: str | None = None) -> Any:
    argv = [
        "archive-extract",
        "--commit",
        archive["commit"] if commit is None else commit,
        "--texts-dir",
        str(archive["out"]),
        "--authorized-local-use",
        *extra,
    ]
    return archive["tool"].main(argv)


def test_a_legal_synthetic_archive_extracts_and_restores_byte_for_byte(
    archive: dict[str, Any],
) -> None:
    assert _direct(archive) == 0
    assert (archive["out"] / "a.texts.jsonl").is_file()
    assert not (archive["repo"] / "data/a.json").exists()  # texts only, never the original
    tool = archive["tool"]
    restored = tool.restore(
        archive["artifacts"], texts_dir=archive["out"], authorized_local_use=True
    )
    assert restored == 0
    assert (archive["repo"] / "data/a.json").read_bytes() == SAMPLE.encode("utf-8")


def test_the_cli_and_a_direct_call_both_succeed_without_automation_variables(
    archive: dict[str, Any],
) -> None:
    assert _cli(archive) == 0
    first = (archive["out"] / "a.texts.jsonl").read_bytes()
    (archive["out"] / "a.texts.jsonl").unlink()
    assert _direct(archive) == 0
    assert (archive["out"] / "a.texts.jsonl").read_bytes() == first


@pytest.mark.parametrize("value", ["true", "1", "", "false", "0", "no"])
@pytest.mark.parametrize("variable", AUTOMATION_ENV_VARS)
def test_any_automation_variable_refuses_by_presence(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    monkeypatch.setenv(variable, value)
    assert automation_markers({variable: value}) == [variable]
    reads = _forbid_git_and_reads(monkeypatch, archive["tool"])
    with pytest.raises(WithheldTextError, match=rf"CI or release automation \({variable} is set"):
        _direct(archive)
    with pytest.raises(SystemExit) as refused:
        _cli(archive)
    assert refused.value.code == 2
    assert reads == []
    assert not archive["out"].exists()


@pytest.mark.parametrize("authorized", [False, None, "yes", 1, "True"])
def test_a_direct_call_needs_an_explicit_authorisation(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, authorized: object
) -> None:
    reads = _forbid_git_and_reads(monkeypatch, archive["tool"])
    with pytest.raises(WithheldTextError, match="authorized_local_use=True"):
        _direct(archive, authorized_local_use=authorized)
    assert reads == [] and not archive["out"].exists()
    with pytest.raises(WithheldTextError, match="authorized_local_use=True"):
        archive["tool"].restore(
            archive["artifacts"], texts_dir=archive["out"], authorized_local_use=authorized
        )


@pytest.mark.parametrize(
    "commit",
    ["", "HEAD", "e3bac84", "0" * 40, "0" * 64, "E" * 40, None],
)
def test_only_the_full_registered_commit_is_accepted(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, commit: Any
) -> None:
    well_formed = isinstance(commit, str) and bool(
        re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit)
    )
    if well_formed:  # passes the format check: the trusted registry is read, no original
        reads = _watch_original_reads(monkeypatch, archive["tool"])
    else:
        reads = _forbid_git_and_reads(monkeypatch, archive["tool"])
    with pytest.raises(WithheldTextError, match="commit"):
        _direct(archive, commit=commit)
    if commit is not None:
        assert _cli(archive, commit=commit) == 2
    assert reads == [] and not archive["out"].exists()


def test_an_empty_selection_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_git_and_reads(monkeypatch, archive["tool"])
    argv = [
        "--only",
        "no-such-artifact",
        "archive-extract",
        "--commit",
        archive["commit"],
        "--texts-dir",
        str(archive["out"]),
        "--authorized-local-use",
    ]
    assert archive["tool"].main(argv) == 2
    with pytest.raises(WithheldTextError, match="no registered artifact"):
        archive["tool"].archive_extract(
            [], commit=archive["commit"], texts_dir=archive["out"], authorized_local_use=True
        )
    assert not archive["out"].exists()


def test_a_missing_local_blob_leaves_no_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for variable in AUTOMATION_ENV_VARS:
        monkeypatch.delenv(variable, raising=False)
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")
    commit = _commit(repo)  # holds a.json only; b.json is registered but absent
    (repo / "data/a.json").unlink()
    registry = _registry(repo, commit, ["a", "b"])
    tool = _tool()
    monkeypatch.setattr(tool, "REPO", repo)
    monkeypatch.setattr(tool, "REGISTRY", registry)
    _trust(monkeypatch, tool, repo)
    out = tmp_path / "texts"
    artifacts = load_registry(registry.read_text(encoding="utf-8"))
    with pytest.raises(WithheldTextError, match="not in the local object store"):
        tool.archive_extract(artifacts, commit=commit, texts_dir=out, authorized_local_use=True)
    # a.json was readable, but nothing is written unless every artifact checks out.
    assert not out.exists()
    argv = ["archive-extract", "--commit", commit, "--texts-dir", str(out)]
    assert tool.main([*argv, "--authorized-local-use"]) == 2
    assert not out.exists()


def test_git_runs_with_every_transport_disallowed(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.run

    def spy(argv: list[str], **kwargs: Any) -> Any:
        calls.append((argv, kwargs["env"]))
        return real(argv, **kwargs)

    monkeypatch.setattr(archive["tool"].subprocess, "run", spy)
    assert _direct(archive) == 0
    # the trusted registry (rev-parse, cat-file of its blob), then the original
    assert len(calls) == 3
    for argv, env in calls:
        assert argv[:3] == ["git", "-c", "protocol.allow=never"]
        for name, value in GIT_LOCAL_ONLY_ENV.items():
            assert env[name] == value
    assert calls[0][0][-1] == f"{archive['anchor'].commit}:registry.json"
    assert calls[1][0][-2:] == ["blob", archive["anchor"].blob]
    assert calls[2][0][-2:] == ["blob", f"{archive['commit']}:data/a.json"]


def test_a_partial_clone_never_fetches_the_missing_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A blobless clone of a local repository: the original's blob is not in the
    # clone's object store, and the clone's own config re-allows the file
    # transport. The archive read must fail without fetching anything.
    for variable in AUTOMATION_ENV_VARS:
        monkeypatch.delenv(variable, raising=False)
    source = tmp_path / "source"
    (source / "data").mkdir(parents=True)
    (source / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")
    commit = _commit(source)
    _git(source, "config", "uploadpack.allowFilter", "true")
    _git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
    clone = tmp_path / "clone"
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--filter=blob:none",
            "--no-checkout",
            f"file://{source}",
            str(clone),
        ],
        check=True,
        capture_output=True,
    )
    _git(clone, "config", "protocol.file.allow", "always")

    def objects() -> int:
        counts = dict(line.split(": ") for line in _git(clone, "count-objects", "-v").splitlines())
        return int(counts["count"]) + int(counts["in-pack"])

    (clone / "data").mkdir()
    registry = _registry(clone, commit, ["a"])
    tool = _tool()
    monkeypatch.setattr(tool, "REPO", clone)
    monkeypatch.setattr(tool, "REGISTRY", registry)
    out = tmp_path / "texts"
    _git(clone, "reset", "-q")  # a no-checkout clone: start from an empty index
    _trust(monkeypatch, tool, clone)
    before = objects()
    artifacts = load_registry(registry.read_text(encoding="utf-8"))
    with pytest.raises(WithheldTextError, match="nothing is fetched"):
        tool.archive_extract(artifacts, commit=commit, texts_dir=out, authorized_local_use=True)
    assert objects() == before
    assert not out.exists()


def test_the_guard_checks_authorisation_before_the_environment() -> None:
    artifact = WithheldArtifact(
        name="s",
        original_path="data/s.json",
        original_sha256="0" * 64,
        original_commit="a" * 40,
        withheld_path="data/s.withheld.json",
        withheld_sha256="0" * 64,
        texts_path="data/external/s.texts.jsonl",
        fields=("expected_answer",),
        keep_sha256=frozenset(),
        values_withheld=0,
    )
    allowed = {"commit": "a" * 40, "registered": lambda: [artifact]}
    with pytest.raises(WithheldTextError, match="authorized_local_use"):
        require_archive_extract_allowed(
            [artifact], authorized_local_use=False, environ={"CI": ""}, **allowed
        )
    with pytest.raises(WithheldTextError, match="CI is set"):
        require_archive_extract_allowed(
            [artifact], authorized_local_use=True, environ={"CI": ""}, **allowed
        )
    require_archive_extract_allowed([artifact], authorized_local_use=True, environ={}, **allowed)
    with pytest.raises(WithheldTextError, match="not an entry of the trusted"):
        require_archive_extract_allowed(
            [artifact], commit="a" * 40, authorized_local_use=True, environ={}, registered=list
        )

    def never() -> list[WithheldArtifact]:
        raise AssertionError("the registry is read only after the cheap checks")

    for refused in ({"authorized_local_use": False}, {"environ": {"CI": "0"}}, {"commit": "HEAD"}):
        kwargs: dict[str, Any] = {
            "commit": "a" * 40,
            "authorized_local_use": True,
            "environ": {},
            "registered": never,
        } | refused
        with pytest.raises(WithheldTextError):
            require_archive_extract_allowed([artifact], **kwargs)


# ------------------------------------------- round 6 review: other direct paths
@pytest.mark.parametrize(
    "change",
    [
        {"original_path": "data/secret.json"},
        {"texts_path": "data/external/other.texts.jsonl"},
        {"original_sha256": "1" * 64},
        {"name": "a2"},
    ],
)
def test_a_direct_call_accepts_only_artifacts_of_the_committed_registry(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, change: dict[str, str]
) -> None:
    # A caller-built artifact pinned to the registered commit but naming another
    # file (or anything else) is refused before git, reads or output.
    forged = [dataclasses.replace(archive["artifacts"][0], **change)]
    reads = _watch_original_reads(monkeypatch, archive["tool"])
    with pytest.raises(WithheldTextError, match="not an entry of the trusted"):
        archive["tool"].archive_extract(
            forged, commit=archive["commit"], texts_dir=archive["out"], authorized_local_use=True
        )
    assert reads == [] and not archive["out"].exists()


def test_withhold_writes_texts_only_with_an_explicit_authorisation(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    tool, repo = archive["tool"], archive["repo"]
    (repo / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")  # local original
    texts = repo / "data/external/a.texts.jsonl"
    with pytest.raises(SystemExit) as refused:
        tool.main(["withhold", "--write-texts"])
    assert refused.value.code == 2 and not texts.exists()
    for authorized in (False, None, "yes", 1):
        args = argparse.Namespace(write_texts=True, authorized_local_use=authorized)
        with pytest.raises(WithheldTextError, match="withhold --write-texts"):
            tool.withhold(archive["artifacts"], args)
        assert not texts.exists()
    with pytest.raises(WithheldTextError, match="withhold --write-texts"):
        tool.withhold(archive["artifacts"], argparse.Namespace(write_texts=True))
    # Regenerating only the committed withheld file needs no statement.
    assert tool.main(["withhold"]) == 0 and not texts.exists()
    assert tool.main(["withhold", "--write-texts", "--authorized-local-use"]) == 0
    assert texts.is_file()


def _scan_tool() -> ModuleType:
    path = REPO / "scripts/governance/corpus_exposure_scan.py"
    spec = importlib.util.spec_from_file_location("corpus_exposure_scan_r6", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_exposure_scan_reads_git_locally_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan = _scan_tool()
    assert scan.GIT_LOCAL_ONLY_ENV == GIT_LOCAL_ONLY_ENV
    assert scan.GIT_LOCAL_ONLY_CONFIG == GIT_LOCAL_ONLY_CONFIG
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")
    _commit(repo)
    monkeypatch.chdir(repo)
    calls: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.run

    def spy(argv: list[str], **kwargs: Any) -> Any:
        calls.append((argv, kwargs["env"]))
        return real(argv, **kwargs)

    monkeypatch.setattr(scan.subprocess, "run", spy)
    entries = scan.tree("HEAD")
    assert [path for _, path in entries] == ["data/a.json"]
    assert dict(scan.blobs(b for b, _ in entries))[entries[0][0]] == SAMPLE.encode("utf-8")
    assert scan.history_objects()
    assert calls
    for argv, env in calls:
        assert argv[:3] == ["git", "-c", "protocol.allow=never"]
        assert all(env[name] == value for name, value in GIT_LOCAL_ONLY_ENV.items())


def test_the_exposure_scan_never_fetches_from_a_partial_clone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "source"
    (source / "data").mkdir(parents=True)
    (source / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")
    _commit(source)
    _git(source, "config", "uploadpack.allowFilter", "true")
    _git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
    clone = tmp_path / "clone"
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--filter=blob:none",
            "--no-checkout",
            f"file://{source}",
            str(clone),
        ],
        check=True,
        capture_output=True,
    )
    _git(clone, "config", "protocol.file.allow", "always")

    def objects() -> int:
        counts = dict(line.split(": ") for line in _git(clone, "count-objects", "-v").splitlines())
        return int(counts["count"]) + int(counts["in-pack"])

    before = objects()
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        json.dumps({"document_id": "d", "title": "合成标题", "text": "合成答案一合成答案二"})
        + "\n",
        encoding="utf-8",
    )
    out = tmp_path / "exposure.json"
    monkeypatch.chdir(clone)
    scan = _scan_tool()
    argv = ["--reference", str(corpus), "--ref", "HEAD", "--history", "--out", str(out)]
    assert scan.main(argv) == 2
    assert objects() == before
    assert not out.exists()
