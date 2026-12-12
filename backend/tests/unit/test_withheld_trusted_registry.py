"""Round 7 (PR #10): archive-extract trusts only the anchored, reviewed registry.

Contract:

* the registry that decides which artifacts and commit an archive read may
  touch is the version pinned by ``TRUSTED_REGISTRY`` (commit, git blob id,
  content sha256), read from the LOCAL object store and checked against both
  hashes; there is no argument, option or variable to name another version;
* while the working-tree registry differs from it - edited, extended, replaced,
  deleted, or replaced by a later commit - archive-extract refuses;
* a missing anchor object refuses without fetching;
* every check runs before any read of an original and before any output; the
  CLI and a direct call behave the same;
* the round-6 conditions (explicit authorisation, no CI, local-only git,
  missing-blob handling, registered artifacts only) are unchanged.

Synthetic text and temporary git repositories only.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.benchmark.withheld import (
    TRUSTED_REGISTRY,
    RegistryAnchor,
    WithheldTextError,
    git_blob_id,
    load_registry,
    sha256_text,
    trusted_registry_entries,
    withhold,
)
from tests.unit.test_withheld_archive_guard import (
    REPO,
    SAMPLE,
    _git,
    _tool,
    _trust,
    _watch_original_reads,
)
from tests.unit.test_withheld_archive_guard import archive as _archive_fixture

archive = _archive_fixture  # the shared synthetic-repository fixture

SECRET = '{"cases": [{"id": "s", "expected_answer": "未批准的合成文本"}]}\n'


def _refused_everywhere(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, match: str, only: str = "a"
) -> None:
    """The CLI and a direct call both refuse, reading no original, writing nothing."""

    touched = _watch_original_reads(monkeypatch, archive["tool"])
    registry = archive["registry"]
    worktree = load_registry(registry.read_text(encoding="utf-8")) if registry.exists() else []
    selections = [archive["artifacts"]]
    if worktree:  # also the entries the edited working tree offers
        selections.append([a for a in worktree if a.name == only] or worktree)
    for artifacts in selections:
        with pytest.raises(WithheldTextError, match=match):
            archive["tool"].archive_extract(
                artifacts,
                commit=archive["commit"],
                texts_dir=archive["out"],
                authorized_local_use=True,
            )
    argv = ["--only", only, "archive-extract", "--commit", archive["commit"]]
    argv += ["--texts-dir", str(archive["out"]), "--authorized-local-use"]
    if registry.exists():
        assert archive["tool"].main(argv) == 2
    assert touched == []
    assert not archive["out"].exists()


def _entry(archive: dict[str, Any], name: str, text: str, path: str) -> dict[str, Any]:
    held, texts = withhold(text, ["expected_answer"])
    return {
        "name": name,
        "original_path": path,
        "original_sha256": sha256_text(text),
        "original_commit": archive["commit"],
        "withheld_path": f"data/{name}.withheld.json",
        "withheld_sha256": sha256_text(held),
        "texts_path": f"data/external/{name}.texts.jsonl",
        "fields": ["expected_answer"],
        "values_withheld": len(texts),
    }


def _edit(archive: dict[str, Any], change: Any) -> None:
    payload = json.loads(archive["registry"].read_text(encoding="utf-8"))
    change(payload)
    archive["registry"].write_text(json.dumps(payload), encoding="utf-8")


# ----------------------------------------------------------- the legal path
def test_the_trusted_registry_allows_the_registered_extract(archive: dict[str, Any]) -> None:
    assert (
        archive["tool"].archive_extract(
            archive["artifacts"],
            commit=archive["commit"],
            texts_dir=archive["out"],
            authorized_local_use=True,
        )
        == 0
    )
    (archive["out"] / "a.texts.jsonl").unlink()
    argv = ["archive-extract", "--commit", archive["commit"], "--texts-dir", str(archive["out"])]
    assert archive["tool"].main([*argv, "--authorized-local-use"]) == 0
    assert (archive["out"] / "a.texts.jsonl").is_file()


# ----------------------------------------------------------- a modified registry
@pytest.mark.parametrize(
    "field",
    ["original_path", "original_sha256", "original_commit", "texts_path", "withheld_path"],
)
def test_an_edited_working_tree_entry_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    value = {
        "original_path": "data/secret.json",
        "original_sha256": "1" * 64,
        "original_commit": "2" * 40,
        "texts_path": "data/external/elsewhere.texts.jsonl",
        "withheld_path": "data/other.withheld.json",
    }[field]
    _edit(archive, lambda payload: payload["artifacts"][0].__setitem__(field, value))
    _refused_everywhere(archive, monkeypatch, "differs from the trusted registry")


def test_an_uncommitted_new_entry_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = _entry(archive, "secret", SECRET, "data/secret.json")
    _edit(archive, lambda payload: payload["artifacts"].append(entry))
    _refused_everywhere(archive, monkeypatch, "differs from the trusted registry", only="secret")


def test_an_unapproved_entry_committed_later_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The working tree equals the new HEAD: comparing with HEAD would pass.
    entry = _entry(archive, "secret", SECRET, "data/secret.json")
    _edit(archive, lambda payload: payload["artifacts"].append(entry))
    repo = archive["repo"]
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "x")
    assert _git(repo, "status", "--porcelain") == ""
    _refused_everywhere(archive, monkeypatch, "differs from the trusted registry", only="secret")


def test_a_deleted_working_tree_registry_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    archive["registry"].unlink()
    _refused_everywhere(archive, monkeypatch, "differs from the trusted registry")


def test_legal_and_forged_artifacts_mixed_are_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    legal = archive["artifacts"][0]
    forged = dataclasses.replace(legal, name="b", original_path="data/secret.json")
    touched = _watch_original_reads(monkeypatch, archive["tool"])
    for selection in ([legal, forged], [forged, legal]):
        with pytest.raises(WithheldTextError, match="not an entry of the trusted"):
            archive["tool"].archive_extract(
                selection,
                commit=archive["commit"],
                texts_dir=archive["out"],
                authorized_local_use=True,
            )
    assert touched == [] and not archive["out"].exists()


# ----------------------------------------------------------- a broken anchor
@pytest.mark.parametrize(
    "broken",
    [
        {"blob": "3" * 40},  # no such object in the local store
        {"commit": "4" * 40},  # no such commit
        {"sha256": "5" * 64},  # the blob is right, the content hash is not
        {"path": "other.json"},  # the commit has no registry there
    ],
)
def test_a_missing_or_mismatching_anchor_object_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, broken: dict[str, str]
) -> None:
    monkeypatch.setattr(
        archive["tool"], "TRUSTED_REGISTRY", dataclasses.replace(archive["anchor"], **broken)
    )
    _refused_everywhere(archive, monkeypatch, "trusted registry")


def test_an_anchor_at_the_original_commit_names_no_registry(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A real, local commit that does not hold the reviewed registry.
    monkeypatch.setattr(
        archive["tool"],
        "TRUSTED_REGISTRY",
        dataclasses.replace(archive["anchor"], commit=archive["commit"]),
    )
    _refused_everywhere(archive, monkeypatch, "trusted registry")


def test_the_anchor_verification_checks_both_hashes() -> None:
    raw = b'{"artifacts": []}'
    anchor = RegistryAnchor("r.json", "6" * 40, git_blob_id(raw), hashlib.sha256(raw).hexdigest())
    assert trusted_registry_entries(raw, anchor) == []
    for tampered in (raw + b" ", raw.replace(b"[]", b"[ ]")):
        with pytest.raises(WithheldTextError, match="trusted registry"):
            trusted_registry_entries(tampered, anchor)
    assert (
        git_blob_id(raw)
        == subprocess.run(
            ["git", "hash-object", "--stdin"], input=raw, capture_output=True, check=True
        )
        .stdout.decode()
        .strip()
    )


# ----------------------------------------------------------- no way to name another version
def test_no_caller_can_choose_the_trusted_version(capsys: pytest.CaptureFixture[str]) -> None:
    from tests.unit.test_withheld_archive_guard import _tool

    tool = _tool()
    assert set(inspect.signature(tool.archive_extract).parameters) == {
        "artifacts",
        "commit",
        "texts_dir",
        "authorized_local_use",
    }
    assert set(inspect.signature(tool.trusted_registry).parameters) == set()
    with pytest.raises(SystemExit):
        tool.main(["archive-extract", "--help"])
    options = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", capsys.readouterr().out))
    assert options == {"--help", "--commit", "--texts-dir", "--authorized-local-use"}


# ----------------------------------------------------------- the real anchor
def test_the_committed_registry_is_the_anchored_one() -> None:
    raw = (REPO / TRUSTED_REGISTRY.path).read_bytes()
    assert git_blob_id(raw) == TRUSTED_REGISTRY.blob
    assert hashlib.sha256(raw).hexdigest() == TRUSTED_REGISTRY.sha256
    assert trusted_registry_entries(raw, TRUSTED_REGISTRY)
    resolved = subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "--verify", "--quiet",
         f"{TRUSTED_REGISTRY.commit}:{TRUSTED_REGISTRY.path}"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if resolved.returncode == 0:  # a shallow checkout may not hold the reviewed commit
        assert resolved.stdout.strip() == TRUSTED_REGISTRY.blob


# ------------------------------------------- after the independent review (round 7)
def test_replace_refs_and_git_variables_cannot_redirect_the_pinned_read(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``refs/replace`` and inherited GIT_* variables do not change what is read."""

    repo = archive["repo"]
    blob = _git(repo, "rev-parse", f"{archive['commit']}:data/a.json")
    other = (
        subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=SAMPLE.replace("1", "2").encode(),
            check=True,
            capture_output=True,
        )
        .stdout.decode()
        .strip()
    )
    _git(repo, "replace", blob, other)  # would make commit:data/a.json other content
    mirror = tmp_path / "mirror.git"
    _git(tmp_path, "init", "-q", "--bare", str(mirror))
    monkeypatch.setenv("GIT_DIR", str(mirror))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(mirror / "objects"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "index"))
    assert (
        archive["tool"].archive_extract(
            archive["artifacts"],
            commit=archive["commit"],
            texts_dir=archive["out"],
            authorized_local_use=True,
        )
        == 0
    )
    assert (archive["out"] / "a.texts.jsonl").is_file()
    env = archive["tool"].git_local_env({"GIT_DIR": "x", "GIT_CONFIG_COUNT": "1", "HOME": "h"})
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1" and env["HOME"] == "h"
    assert "GIT_DIR" not in env and "GIT_CONFIG_COUNT" not in env


def test_a_symlinked_working_tree_registry_is_refused(
    archive: dict[str, Any], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_bytes(archive["registry"].read_bytes())  # byte-identical content
    archive["registry"].unlink()
    archive["registry"].symlink_to(elsewhere)
    _refused_everywhere(archive, monkeypatch, "differs from the trusted registry")


def test_a_non_utf8_original_is_a_refusal_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for variable in ("CI", "GITHUB_ACTIONS"):
        monkeypatch.delenv(variable, raising=False)
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "data/a.json").write_bytes(b'{"expected_answer": "\xff\xfe"}')
    _git(tmp_path, "init", "-q", str(repo))
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "s")
    commit = _git(repo, "rev-parse", "HEAD")
    (repo / "data/a.json").unlink()
    row = {
        "name": "a",
        "original_path": "data/a.json",
        "original_sha256": "3" * 64,
        "original_commit": commit,
        "withheld_path": "data/a.withheld.json",
        "withheld_sha256": "4" * 64,
        "texts_path": "data/external/a.texts.jsonl",
        "fields": ["expected_answer"],
        "values_withheld": 1,
    }
    registry = repo / "registry.json"
    registry.write_text(json.dumps({"artifacts": [row]}), encoding="utf-8")
    tool = _tool()
    monkeypatch.setattr(tool, "REPO", repo)
    monkeypatch.setattr(tool, "REGISTRY", registry)
    _trust(monkeypatch, tool, repo)
    out = tmp_path / "texts"
    argv = ["archive-extract", "--commit", commit, "--texts-dir", str(out)]
    assert tool.main([*argv, "--authorized-local-use"]) == 2
    assert "is not UTF-8 text" in capsys.readouterr().err
    assert not out.exists()


_PLAIN_ROW = {
    "name": "a",
    "original_path": "data/a.json",
    "original_sha256": "1" * 64,
    "original_commit": "2" * 40,
    "withheld_path": "data/a.withheld.json",
    "withheld_sha256": "3" * 64,
    "texts_path": "data/external/a.texts.jsonl",
    "fields": ["expected_answer"],
    "values_withheld": 1,
}


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("original_path", "../outside.json", "not a plain path"),
        ("original_path", "/etc/outside.json", "not a plain path"),
        ("withheld_path", "data/./a.withheld.json", "not a plain path"),
        ("texts_path", "data\\external\\a.texts.jsonl", "not a plain path"),
        ("withheld_path", "data/a.json", "paths must be distinct"),
        ("withheld_sha256", "", "is not a sha256"),
        ("original_sha256", "A" * 64, "is not a sha256"),
        ("fields", [], "nothing is withheld"),
        ("values_withheld", 0, "nothing is withheld"),
    ],
)
def test_every_tool_refuses_a_structurally_unsafe_registry_entry(
    archive: dict[str, Any], field: str, value: Any, match: str
) -> None:
    """``withhold``, ``restore`` and ``verify`` read the working-tree registry too.

    They operate on local inputs the owner supplies, so they are not bound to the
    anchor; but no entry can direct a read or write outside the repository, skip
    a hash check, or turn a withheld file into a verbatim copy of its original.
    """

    with pytest.raises(WithheldTextError, match=match):
        load_registry(json.dumps({"artifacts": [{**_PLAIN_ROW, field: value}]}))
    _edit(archive, lambda payload: payload["artifacts"][0].__setitem__(field, value))
    (archive["repo"] / "data/a.json").write_text(SAMPLE, encoding="utf-8", newline="")
    before = sorted(p for p in archive["repo"].rglob("*") if ".git" not in p.parts)
    for command in (["withhold"], ["verify"]):
        assert archive["tool"].main(command) == 2
    assert sorted(p for p in archive["repo"].rglob("*") if ".git" not in p.parts) == before
