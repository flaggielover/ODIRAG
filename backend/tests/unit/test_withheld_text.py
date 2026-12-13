"""Withheld evaluation text: exact restoration, registry consistency, and the exposure scan."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.benchmark.withheld import (
    PLACEHOLDER_PREFIX,
    RegistryAnchor,
    WithheldTextError,
    load_registry,
    restore,
    sha256_text,
    string_tokens,
    withheld_values,
    withhold,
)

REPO = Path(__file__).resolve().parents[3]
REGISTRY = REPO / "data/evaluation/v2/legacy_phase_j/withheld.json"

SAMPLE = (
    '{\n  "cases": [\n    {\n      "id": "a",\n'
    '      "expected_answer": "第一条 \\"引号\\" 与 \\u4e2d",\n'
    '      "notes": "第一条 \\"引号\\" 与 \\u4e2d",\n'
    '      "nested": {"expected_answer": ["x", 1]}\n'
    '    },\n    {"id": "b", "expected_answer": "拒答", "expected_answer_points": []}\n  ]\n}\n'
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_tokens_know_their_field_including_array_elements() -> None:
    tokens = [token for token in string_tokens(SAMPLE) if not token.is_key]
    fields = {(token.field, token.value) for token in tokens}
    assert ("expected_answer", '第一条 "引号" 与 中') in fields
    assert ("notes", '第一条 "引号" 与 中') in fields
    assert ("expected_answer", "x") in fields  # array element under its array's key
    assert ("id", "a") in fields


def test_withhold_touches_only_named_fields_and_restores_byte_for_byte() -> None:
    held, texts = withhold(SAMPLE, ["expected_answer"], keep=lambda value: value == "拒答")
    assert withheld_values(held) == 2 == len(texts)
    parsed = json.loads(held)
    assert parsed["cases"][0]["expected_answer"].startswith(PLACEHOLDER_PREFIX)
    assert parsed["cases"][0]["notes"] == '第一条 "引号" 与 中'  # same text, other field: kept
    assert parsed["cases"][1]["expected_answer"] == "拒答"  # exempted
    assert held.count("\n") == SAMPLE.count("\n")  # layout unchanged
    assert restore(held, texts, _sha(SAMPLE)) == SAMPLE


def test_withhold_works_line_by_line_on_jsonl() -> None:
    raw = '{"id": "1", "points": ["甲", "乙"]}\n{"id": "2", "points": []}\n'
    held, texts = withhold(raw, ["points"])
    assert [json.loads(line)["id"] for line in held.splitlines()] == ["1", "2"]
    assert len(texts) == 2
    assert restore(held, texts, _sha(raw)) == raw


def test_restore_refuses_missing_altered_or_mismatched_text() -> None:
    held, texts = withhold(SAMPLE, ["expected_answer"])
    with pytest.raises(WithheldTextError, match="no text"):
        restore(held, texts[:1], _sha(SAMPLE))
    tampered = [dict(texts[0], raw='"改过的"'), *texts[1:]]
    with pytest.raises(WithheldTextError, match="does not match"):
        restore(held, tampered, _sha(SAMPLE))
    with pytest.raises(WithheldTextError, match="hashes to"):
        restore(held, texts, "0" * 64)


def test_withholding_twice_changes_nothing() -> None:
    held, _ = withhold(SAMPLE, ["expected_answer"])
    again, texts = withhold(held, ["expected_answer"])
    assert again == held and texts == []


# --------------------------------------------------------------------------- #
# The committed withheld files
# --------------------------------------------------------------------------- #
def _artifacts() -> list:  # type: ignore[type-arg]
    return load_registry(REGISTRY.read_text(encoding="utf-8"))


def test_registry_matches_the_committed_withheld_files() -> None:
    artifacts = _artifacts()
    assert {artifact.name for artifact in artifacts} == {
        "phase_j_draft",
        "legacy_phase_j_items",
    }
    for artifact in artifacts:
        raw = (REPO / artifact.withheld_path).read_text(encoding="utf-8")
        assert sha256_text(raw) == artifact.withheld_sha256
        assert withheld_values(raw) == artifact.values_withheld == 90
        for token in string_tokens(raw):
            if not token.is_key and token.field in artifact.fields:
                assert token.value.startswith(PLACEHOLDER_PREFIX) or (
                    sha256_text(token.value) in artifact.keep_sha256
                )


def test_withheld_draft_keeps_every_label_and_id() -> None:
    draft = json.loads(
        (REPO / "data/evaluation/v2/legacy_phase_j/phase_j_draft.withheld.json").read_text(
            encoding="utf-8"
        )
    )
    cases = draft["cases"]
    assert len(cases) == draft["question_count"] == 100
    assert sum(case["should_refuse"] for case in cases) == 10
    assert all(case["question"] and case["expected_documents"] is not None for case in cases)


def test_legacy_manifest_still_pins_the_original_items() -> None:
    manifest = json.loads(
        (REPO / "data/evaluation/v2/legacy_phase_j/manifest.json").read_text(encoding="utf-8")
    )
    items = next(a for a in _artifacts() if a.name == "legacy_phase_j_items")
    draft = next(a for a in _artifacts() if a.name == "phase_j_draft")
    assert manifest["items_sha256"] == items.original_sha256
    assert manifest["parent"].endswith(draft.original_sha256)


def test_originals_are_not_tracked() -> None:
    tracked = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "--", "data/evaluation", "data/external"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    for artifact in _artifacts():
        assert artifact.original_path not in tracked
        assert artifact.texts_path not in tracked


@pytest.mark.parametrize("name", ["phase_j_draft", "legacy_phase_j_items"])
def test_local_original_round_trips_when_present(name: str) -> None:
    artifact = next(a for a in _artifacts() if a.name == name)
    original = REPO / artifact.original_path
    if not original.exists():
        pytest.skip("original not restored in this checkout")
    raw = original.read_text(encoding="utf-8")
    held, texts = artifact.withhold(raw)
    assert held == (REPO / artifact.withheld_path).read_text(encoding="utf-8")
    assert artifact.restore(held, texts) == raw


# --------------------------------------------------------------------------- #
# Exposure scan (reports counts and hashes, never text)
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def scan() -> ModuleType:
    path = REPO / "scripts/governance/corpus_exposure_scan.py"
    spec = importlib.util.spec_from_file_location("corpus_exposure_scan", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_scan_finds_split_literals_and_escaped_json_without_writing_text(
    scan: ModuleType, tmp_path: Path
) -> None:
    excerpt = "本办法自二〇二五年一月一日起施行，有效期五年，由省财政厅负责解释。"
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        json.dumps({"document_id": "d1", "title": "某某管理办法", "text": excerpt}) + "\n",
        encoding="utf-8",
    )
    ref = scan.load_reference([corpus], 16)
    source = (
        'X = (\n    "本办法自二〇二五年一月一日起施行，"\n'
        '    "有效期五年，由省财政厅负责解释。"\n)\n'
    )
    row = scan.measure("x.py", source.encode("utf-8"), ref)
    assert row["matched_chars"] == len(scan.normalise(excerpt)) and row["documents"] == 1
    escaped = json.dumps({"answer": excerpt}).encode("utf-8")  # \\uXXXX escapes
    assert scan.measure("y.json", escaped, ref)["longest_run"] == len(scan.normalise(excerpt))
    assert excerpt not in json.dumps(row, ensure_ascii=False)
    assert scan.measure("z.py", "完全无关的合成文本".encode(), ref) is None
    names = scan.measure("n.txt", "联系人张某某".encode(), ref, ["张某某"])
    assert names["personal_name_hits"] == 1 and "张某某" not in json.dumps(names)


def test_tools_fall_back_to_the_withheld_view_only_for_fields_it_keeps(tmp_path: Path) -> None:
    from app.benchmark.withheld import readable_source

    original = REPO / "data/evaluation/phase_j_draft.json"
    view = REPO / "data/evaluation/v2/legacy_phase_j/phase_j_draft.withheld.json"
    if original.exists():
        assert readable_source(original, REPO, ("expected_answer",)) == original
        return
    assert readable_source(original, REPO, ("question", "should_refuse")) == view
    with pytest.raises(WithheldTextError, match="restore"):
        readable_source(original, REPO, ("question", "expected_answer"))
    unrelated = tmp_path / "other.json"
    assert readable_source(unrelated, REPO, ("expected_answer",)) == unrelated


def _withheld_text_tool() -> ModuleType:
    path = REPO / "scripts/governance/withheld_text.py"
    spec = importlib.util.spec_from_file_location("withheld_text", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_restore_is_never_implicit() -> None:
    # round 4: restoring unreleased text needs an explicit statement of authorisation;
    # DG-R: the routine restore reads only an explicit local texts directory.
    tool = _withheld_text_tool()
    for argv in (
        ["restore"],
        ["restore", "--texts-dir", "x"],
        ["restore", "--authorized-local-use"],
        ["restore", "--from-git", "--authorized-local-use", "--texts-dir", "x"],
        ["archive-extract", "--commit", "0" * 40, "--texts-dir", "x"],
        ["archive-extract", "--authorized-local-use", "--texts-dir", "x"],
    ):
        with pytest.raises(SystemExit) as refused:
            tool.main(argv)
        assert refused.value.code == 2, argv


def test_archive_extract_is_refused_under_ci_and_for_another_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _withheld_text_tool()

    def no_git(*args: object, **kwargs: object) -> None:
        raise AssertionError("git must not be called")

    monkeypatch.setattr(tool.subprocess, "run", no_git)
    argv = [
        "archive-extract",
        "--commit",
        "e3bac841830b1ab25c6fa7fbbdbdc3e0b325efe2",
        "--texts-dir",
        str(tmp_path / "texts"),
        "--authorized-local-use",
    ]
    for variable in ("CI", "GITHUB_ACTIONS"):
        monkeypatch.setenv(variable, "true")
        with pytest.raises(SystemExit) as refused:
            tool.main(argv)
        assert refused.value.code == 2
        monkeypatch.delenv(variable)
    wrong = [*argv]
    wrong[2] = "e3bac84"  # an abbreviation or any other commit is not the pinned one
    assert tool.main(wrong) == 2
    assert not (tmp_path / "texts").exists()


def test_archive_extract_then_restore_reproduces_a_synthetic_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Synthetic repository and registry: no real text is restored here.
    tool = _withheld_text_tool()
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    original = repo / "data/sample.json"
    original.write_text(SAMPLE, encoding="utf-8", newline="")

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "-q")
    git("add", "data/sample.json")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "s")
    commit = git("rev-parse", "HEAD")
    withheld_raw, texts = withhold(SAMPLE, ["expected_answer"])
    (repo / "data/sample.withheld.json").write_text(withheld_raw, encoding="utf-8", newline="")
    registry = repo / "registry.json"
    registry.write_text(
        json.dumps(
            {
                "artifacts": [
                    {
                        "name": "sample",
                        "original_path": "data/sample.json",
                        "original_sha256": sha256_text(SAMPLE),
                        "original_commit": commit,
                        "withheld_path": "data/sample.withheld.json",
                        "withheld_sha256": sha256_text(withheld_raw),
                        "texts_path": "data/external/sample.texts.jsonl",
                        "fields": ["expected_answer"],
                        "values_withheld": len(texts),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    # The reviewed registry is committed and pinned as the trust anchor.
    git("add", "registry.json")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "r")
    raw = registry.read_bytes()
    anchor = RegistryAnchor(
        path="registry.json",
        commit=git("rev-parse", "HEAD"),
        blob=git("rev-parse", "HEAD:registry.json"),
        sha256=hashlib.sha256(raw).hexdigest(),
    )
    monkeypatch.setattr(tool, "TRUSTED_REGISTRY", anchor)
    original.unlink()
    monkeypatch.setattr(tool, "REPO", repo)
    monkeypatch.setattr(tool, "REGISTRY", registry)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    texts_dir = tmp_path / "owner-texts"
    assert tool.main(["restore", "--texts-dir", str(texts_dir), "--authorized-local-use"]) == 2
    assert not original.exists()
    argv = ["archive-extract", "--commit", commit, "--texts-dir", str(texts_dir)]
    assert tool.main([*argv, "--authorized-local-use"]) == 0
    assert not original.exists()  # the archive operation writes texts only
    assert tool.main(["restore", "--texts-dir", str(texts_dir), "--authorized-local-use"]) == 0
    assert original.read_bytes() == SAMPLE.encode("utf-8")


def test_no_automation_restores_or_extracts_unreleased_text() -> None:
    automation = [
        *(REPO / ".github/workflows").glob("*.y*ml"),
        *REPO.glob("Dockerfile*"),
        *REPO.glob("docker-compose*.y*ml"),
        *REPO.glob("Makefile"),
        *REPO.glob("scripts/**/*.sh"),
        *REPO.glob("**/pyproject.toml"),
    ]
    assert automation
    for path in automation:
        text = path.read_text(encoding="utf-8", errors="replace")
        assert "withheld_text" not in text and "archive-extract" not in text, path


def test_legacy_import_refuses_the_withheld_view(tmp_path: Path) -> None:
    from app.benchmark.legacy import import_phase_j
    from app.benchmark.schema import load_items

    view = REPO / "data/evaluation/v2/legacy_phase_j/phase_j_draft.withheld.json"
    with pytest.raises(WithheldTextError, match=r"90 value.*withheld placeholders"):
        import_phase_j(view.read_text(encoding="utf-8"), source_path="view.json")
    script = REPO / "scripts/eval/benchmark_v2.py"
    spec = importlib.util.spec_from_file_location("benchmark_v2_cli_dg", script)
    assert spec is not None and spec.loader is not None
    cli = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = cli
    spec.loader.exec_module(cli)
    out = tmp_path / "out"
    assert cli.main(["import-legacy", "--source", str(view), "--out", str(out)]) == 2
    assert not out.exists()  # nothing that looks like a complete benchmark is written
    # A source with real (here synthetic) answers still imports.
    synthetic = {
        "cases": [
            {
                "id": "s1",
                "question": "合成问题：补贴最高多少？",
                "category": "explicit_fact",
                "expected_answer": "合成答案：二十万元",
                "expected_documents": ["d-1"],
                "expected_chunk_ids": ["d-1#0"],
            }
        ]
    }
    source = tmp_path / "synthetic.json"
    source.write_text(json.dumps(synthetic, ensure_ascii=False), encoding="utf-8")
    assert cli.main(["import-legacy", "--source", str(source), "--out", str(out)]) == 0
    (item,) = load_items((out / "items.jsonl").read_text(encoding="utf-8"))
    assert item.expected_answer_points == ["合成答案：二十万元"]
    # Reading question and label metadata from the withheld views stays possible.
    items_view = REPO / "data/evaluation/v2/legacy_phase_j/items.withheld.jsonl"
    items = load_items(items_view.read_text(encoding="utf-8"))
    assert len(items) == 100 and all(item.question for item in items)


def test_local_evaluation_refuses_withheld_answers(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    script = REPO / "scripts/eval/run_local_evaluation.py"
    spec = importlib.util.spec_from_file_location("run_local_evaluation_dg", script)
    assert spec is not None and spec.loader is not None
    runner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = runner
    spec.loader.exec_module(runner)
    questions = tmp_path / "questions.jsonl"
    row = {
        "question_id": "q1",
        "question": "合成问题",
        "query_type": "rag",
        "expected_answer_points": [PLACEHOLDER_PREFIX + "0" * 64],
    }
    questions.write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(WithheldTextError, match="scoring answers"):
        runner._questions(questions)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in [key, *_strings(item)]]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


_MD_MARKER = re.compile(r"^\s*(?:>\s*)*(?:[-*+]\s+|\d+[.)]\s+|#{1,6}\s+)?")
_MD_SPANS = re.compile(r"`([^`]+)`|“([^”]+)”|「([^」]+)」|\"([^\"]+)\"")


def _markdown_strings(text: str) -> list[str]:
    """Candidate whole values in Markdown: lines without list/quote/heading markers, table
    cells, inline code and quoted spans. A value embedded inside a longer sentence is NOT a
    candidate (see the boundary test below)."""

    found: list[str] = []
    for line in text.splitlines():
        body = _MD_MARKER.sub("", line).strip()
        if not body:
            continue
        found.append(body)
        if body.startswith("|"):
            found.extend(cell.strip() for cell in body.strip("|").split("|"))
        for match in _MD_SPANS.finditer(body):
            found.append(next(group for group in match.groups() if group is not None))
    return found


def _tracked_strings(path: Path) -> list[str] | None:
    import ast

    name = path.name
    if not name.endswith((".json", ".jsonl", ".py", ".md")):
        return None
    text = path.read_text(encoding="utf-8")
    if name.endswith(".json"):
        return _strings(json.loads(text))
    if name.endswith(".jsonl"):
        return [s for line in text.splitlines() if line.strip() for s in _strings(json.loads(line))]
    if name.endswith(".py"):
        return [
            node.value
            for node in ast.walk(ast.parse(text))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
    return _markdown_strings(text)


def test_hash_guard_only_decodes_supported_files(tmp_path: Path) -> None:
    binary = tmp_path / "snapshot.png"
    binary.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert _tracked_strings(binary) is None
    with pytest.raises(UnicodeDecodeError):
        _tracked_strings(binary.rename(tmp_path / "invalid.md"))


def test_hash_guard_scope_on_synthetic_text(scan: ModuleType, tmp_path: Path) -> None:
    """DG-R: what the hash-only guard catches, and what it does not.

    Caught: a withheld value that appears whole as a JSON/JSONL value, a Python string
    constant, or a Markdown line, list item, quote, table cell, inline code or quoted span.
    Not caught: a value embedded inside a longer string or sentence, or a fragment of it.
    Hashes of whole values cannot find substrings; that needs the text itself, i.e. the
    exposure scan run locally against authorised texts. Neither replaces human review.
    """

    value = "本细则自二〇三一年一月一日起施行，有效期三年。"  # synthetic
    hashes = {_sha(value)}

    def caught(name: str, text: str) -> bool:
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        strings = _tracked_strings(path)
        assert strings is not None
        return bool({_sha(item) for item in strings} & hashes)

    assert caught("a.json", json.dumps({"answer": value}, ensure_ascii=False))
    assert caught("a.py", f"X = {value!r}\n")
    for markdown in (
        f"> {value}\n",
        f"- {value}\n",
        f"1. {value}\n",
        f"说明：`{value}`\n",
        f"原文为“{value}”。\n",
        f"| 字段 | {value} |\n",
    ):
        assert caught("a.md", markdown), markdown
    embedded_json = json.dumps({"note": f"前文略。{value}后文略。"}, ensure_ascii=False)
    embedded_md = f"会议提到{value}并作了说明。\n"
    fragment = json.dumps({"answer": value[:12]}, ensure_ascii=False)
    for name, text in (("b.json", embedded_json), ("b.md", embedded_md), ("c.json", fragment)):
        assert not caught(name, text), name  # documented boundary of the hash guard
    # The text-based exposure scan finds the embedded copies, given the (synthetic) text.
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        json.dumps({"document_id": "d1", "title": "合成细则", "text": value}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    ref = scan.load_reference([corpus], 16)
    assert scan.measure("b.json", embedded_json.encode("utf-8"), ref) is not None
    assert scan.measure("b.md", embedded_md.encode("utf-8"), ref) is not None


def test_no_tracked_file_holds_a_withheld_value() -> None:
    """Hash-only guard: no committed JSON value, Python string or Markdown segment is a
    withheld text (scope and limits: test_hash_guard_scope_on_synthetic_text)."""

    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=False
    )
    if listed.returncode != 0:
        pytest.skip("not a git checkout: the tracked file list is unavailable")
    withheld: set[str] = set()
    for artifact in load_registry(REGISTRY.read_text(encoding="utf-8")):
        raw = (REPO / artifact.withheld_path).read_text(encoding="utf-8")
        withheld.update(
            token.value[len(PLACEHOLDER_PREFIX) :]
            for token in string_tokens(raw)
            if token.value.startswith(PLACEHOLDER_PREFIX)
        )
    assert len(withheld) >= 90
    leaks: dict[str, int] = {}
    scanned = 0
    for name in listed.stdout.decode("utf-8").split("\0"):
        path = REPO / name
        if not name or not path.is_file():
            continue
        strings = _tracked_strings(path)
        if strings is None:
            continue
        scanned += name.endswith(".md")
        found = {_sha(text) for text in strings} & withheld
        if found:
            leaks[name] = len(found)
    assert scanned > 0  # Markdown is part of the guard
    assert not leaks, f"withheld texts found in tracked files: {leaks}"
