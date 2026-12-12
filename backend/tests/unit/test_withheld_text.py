"""Withheld evaluation text: exact restoration, registry consistency, and the exposure scan."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from app.benchmark.withheld import (
    PLACEHOLDER_PREFIX,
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
    # round 4: restoring unreleased text needs an explicit statement of authorisation
    tool = _withheld_text_tool()
    for argv in (["restore"], ["restore", "--from-git"], ["restore", "--write-texts"]):
        with pytest.raises(SystemExit) as refused:
            tool.main(argv)
        assert refused.value.code == 2


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in [key, *_strings(item)]]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def test_no_tracked_file_holds_a_withheld_value() -> None:
    """Hash-only guard: no committed JSON value or Python string is a withheld text."""

    import ast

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
    for name in listed.stdout.decode("utf-8").split("\0"):
        path = REPO / name
        if not name or not path.is_file():
            continue
        if name.endswith(".json"):
            strings = _strings(json.loads(path.read_text(encoding="utf-8")))
        elif name.endswith(".jsonl"):
            lines = path.read_text(encoding="utf-8").splitlines()
            strings = [s for line in lines if line.strip() for s in _strings(json.loads(line))]
        elif name.endswith(".py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            strings = [
                node.value
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            ]
        else:
            continue
        found = {_sha(text) for text in strings} & withheld
        if found:
            leaks[name] = len(found)
    assert not leaks, f"withheld texts found in tracked files: {leaks}"
