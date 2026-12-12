"""Release boundary of the candidate item build (data governance round).

The corpus excerpts have no confirmed redistribution basis, so the build script must not carry
them: evidence spans are anchors (document prefix, offsets, sha256 of the quote) resolved against
the external corpus. These tests pin that structure, the anchor checks, and that the legacy
draft is read only for its id mapping, so a copy without excerpt text gives the same build.

Answer points are answer keys taken or adapted from the same corpus text; being short does not
make them redistributable (B6-07). They are written as ``A(sha256)``; the tracked items carry
``withheld:sha256:<hex>`` and the full items are rebuilt only from a local external file. The
guard below checks, with hashes only, that no tracked candidate file holds an answer-point text.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[3]
SCRIPT = REPO / "scripts/eval/build_candidate_items.py"
LEGACY_DRAFT = REPO / "data/evaluation/phase_j_draft.json"
EXTERNAL_TEXTS = REPO / "data/external/benchmark_v2/candidate_corpus_v1/texts.jsonl"
ANSWER_POINTS = REPO / "data/external/benchmark_v2/candidate_v1/answer_points.json"
CANDIDATE = REPO / "data/evaluation/v2/candidate_v1_1"
PINNED = {
    "1.0.0": "cce39fd529ea8acf87015ad9b00148fdb5addcc30937dc8cb7486fe10d8584ae",
    "1.1.0": "ff9f44540d6e7f36049972d41917837196d9a1a8e0847ba4ab126051a991854f",
}
_HEX64 = re.compile(r"[0-9a-f]{64}")
_WITHHELD = re.compile(r"withheld:sha256:([0-9a-f]{64})")


@pytest.fixture(scope="module")
def build_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_candidate_items", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _quote_lists(tree: ast.AST) -> list[ast.expr]:
    found: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Spec":
            if len(node.args) >= 7:
                found.append(node.args[6])
            found.extend(kw.value for kw in node.keywords if kw.arg == "quotes")
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "quotes":
                    found.append(value)
    return found


def _point_lists(tree: ast.AST) -> list[ast.expr]:
    found: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Spec":
            if len(node.args) >= 6:
                found.append(node.args[5])
            found.extend(kw.value for kw in node.keywords if kw.arg == "answer_points")
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                # data lists only, not e.g. {"answer_points": texts}
                if (
                    isinstance(key, ast.Constant)
                    and key.value == "answer_points"
                    and isinstance(value, ast.List)
                ):
                    found.append(value)
    return found


def _registered_points() -> set[str]:
    lists = _point_lists(ast.parse(SCRIPT.read_text(encoding="utf-8")))
    return {
        ast.literal_eval(element.args[0])
        for entry in lists
        for element in getattr(entry, "elts", [])
        if isinstance(element, ast.Call)
    }


def _json_strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for key, item in value.items() for s in [key, *_json_strings(item)]]
    if isinstance(value, list):
        return [s for item in value for s in _json_strings(item)]
    return []


def test_build_script_holds_anchors_not_quotes() -> None:
    lists = _quote_lists(ast.parse(SCRIPT.read_text(encoding="utf-8")))
    anchors = [element for entry in lists for element in getattr(entry, "elts", [entry])]
    assert len(anchors) == 71
    for anchor in anchors:
        assert isinstance(anchor, ast.Call) and getattr(anchor.func, "id", None) == "Q"
        prefix, start, end, digest = (ast.literal_eval(arg) for arg in anchor.args)
        assert re.fullmatch(r"[0-9a-f]{8}", prefix)
        assert isinstance(start, int) and isinstance(end, int) and 0 <= start < end
        assert _HEX64.fullmatch(digest)


def test_build_script_holds_answer_point_hashes_not_text() -> None:
    lists = _point_lists(ast.parse(SCRIPT.read_text(encoding="utf-8")))
    points = [element for entry in lists for element in getattr(entry, "elts", [entry])]
    assert len(lists) == 62 and len(points) == 99
    for point in points:
        assert isinstance(point, ast.Call) and getattr(point.func, "id", None) == "A"
        (digest,) = (ast.literal_eval(arg) for arg in point.args)
        assert _HEX64.fullmatch(digest)
    assert len(_registered_points()) == 97


def test_answer_point_resolves_only_the_hashed_text(build_module: ModuleType) -> None:
    text = "有效期3年"
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    point = build_module.A(digest)
    assert point.resolve(None) == f"withheld:sha256:{digest}"
    assert point.resolve({digest: text}) == text
    with pytest.raises(SystemExit):
        point.resolve({digest: "有效期9年"})
    with pytest.raises(SystemExit):
        point.resolve({})


def test_answer_point_texts_are_pinned(build_module: ModuleType, tmp_path: Path) -> None:
    wrong = tmp_path / "answer_points.json"
    wrong.write_text(json.dumps({"answer_points": {"0" * 64: "x"}}), encoding="utf-8")
    with pytest.raises(SystemExit):
        build_module.load_answer_points(wrong)


def test_extraction_needs_authorization_and_pinned_full_files(
    build_module: ModuleType, tmp_path: Path
) -> None:
    junk = tmp_path / "items.jsonl"
    junk.write_text('{"expected_answer_points": ["x"]}\n', encoding="utf-8")
    out = tmp_path / "answer_points.json"
    with pytest.raises(SystemExit) as refused:
        build_module.main(["--extract-answer-points", str(junk), "--out", str(out)])
    assert refused.value.code == 2  # argparse error: --authorized-local-use is missing
    with pytest.raises(SystemExit, match="not a pinned full candidate items file"):
        build_module.main(
            ["--extract-answer-points", str(junk), "--authorized-local-use", "--out", str(out)]
        )
    assert not out.exists()


def test_public_items_withhold_every_answer_point(build_module: ModuleType) -> None:
    registered = _registered_points()
    raw = (CANDIDATE / "items.jsonl").read_bytes()
    rows = [json.loads(line) for line in raw.decode("utf-8").splitlines()]
    points = [point for row in rows for point in row["expected_answer_points"]]
    specs, _ = build_module.corrected_specs("1.1.0")
    assert len(points) == sum(len(spec.answer_points) for spec in specs) > 0
    for point in points:
        match = _WITHHELD.fullmatch(point)
        assert match is not None and match.group(1) in registered
    manifest = json.loads((CANDIDATE / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["items_sha256"] == hashlib.sha256(raw).hexdigest()
    assert any(PINNED["1.1.0"] in line and "B6-07" in line for line in manifest["changelog"])
    corrections = json.loads((CANDIDATE / "corrections.json").read_text(encoding="utf-8"))
    changed = [
        point
        for entry in corrections
        for side in ("old", "new")
        for point in entry[side].get("answer_points", [])
    ]
    assert changed and all(_WITHHELD.fullmatch(point) for point in changed)


def test_no_tracked_candidate_file_holds_an_answer_point_text() -> None:
    # hashes only: the guard works without the texts and never prints one
    registered = _registered_points()
    strings = [
        node.value
        for node in ast.walk(ast.parse(SCRIPT.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    for name in ("items.jsonl", "corrections.json", "manifest.json", "check_report.json"):
        text = (CANDIDATE / name).read_text(encoding="utf-8")
        values = (
            [json.loads(line) for line in text.splitlines()]
            if name.endswith(".jsonl")
            else [json.loads(text)]
        )
        strings.extend(s for value in values for s in _json_strings(value))
    leaked = {hashlib.sha256(s.encode("utf-8")).hexdigest() for s in strings} & registered
    assert not leaked, f"{len(leaked)} answer-point texts found in tracked candidate files"


def test_anchor_resolves_only_the_hashed_text(build_module: ModuleType) -> None:
    text = "第一条 本办法自2025年1月1日起施行。"
    quote = "自2025年1月1日起施行"
    start = text.index(quote)
    digest = hashlib.sha256(quote.encode("utf-8")).hexdigest()
    document = SimpleNamespace(text=text)
    anchor = build_module.Q("0cc6fb0a", start, start + len(quote), digest)
    assert anchor.resolve(document) == quote
    with pytest.raises(SystemExit):
        anchor.resolve(SimpleNamespace(text=text.replace("2025", "2026")))
    with pytest.raises(SystemExit):
        build_module.Q("0cc6fb0a", start + 1, start + len(quote) + 1, digest).resolve(document)
    with pytest.raises(SystemExit):
        build_module.Q("0cc6fb0a", 5, 5, hashlib.sha256(b"").hexdigest()).resolve(document)


def test_published_change_log_carries_hashes_not_text(build_module: ModuleType) -> None:
    digest = "a" * 64
    plain = build_module._plain([build_module.Q("0cc6fb0a", 1, 9, digest), build_module.A(digest)])
    assert plain == [
        {"document_prefix": "0cc6fb0a", "quote_sha256": digest},
        f"withheld:sha256:{digest}",
    ]


@pytest.mark.skipif(not LEGACY_DRAFT.exists(), reason="legacy draft withheld from this checkout")
def test_legacy_draft_is_read_only_for_its_id_mapping(
    build_module: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = json.loads(LEGACY_DRAFT.read_text(encoding="utf-8"))
    original = build_module._legacy_chunks()
    for case in draft["cases"]:
        case["expected_answer"] = ""
        case["question"] = ""
    withdrawn = tmp_path / "phase_j_draft.json"
    withdrawn.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(build_module, "LEGACY_DRAFT", withdrawn)
    assert build_module._legacy_chunks() == original
    draft["cases"][0]["expected_chunk_ids"] = ["changed"]
    withdrawn.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SystemExit):
        build_module._legacy_chunks()


@pytest.mark.skipif(
    not (EXTERNAL_TEXTS.exists() and ANSWER_POINTS.exists() and LEGACY_DRAFT.exists()),
    reason="external corpus text, answer-point texts or the legacy draft is not present",
)
@pytest.mark.parametrize("version", sorted(PINNED))
def test_anchored_build_reproduces_the_pinned_items(build_module: ModuleType, version: str) -> None:
    items, _ = build_module.build(version, build_module.load_answer_points(ANSWER_POINTS))
    if version != "1.0.0":
        items = build_module.redact_spans(items)
    text = build_module.items_to_jsonl(items)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == PINNED[version]


@pytest.mark.skipif(
    not (EXTERNAL_TEXTS.exists() and LEGACY_DRAFT.exists()),
    reason="external corpus text or the legacy draft is not present",
)
def test_public_build_reproduces_the_tracked_items(build_module: ModuleType) -> None:
    # needs the corpus text for the span anchors, never the answer-point texts
    items, _ = build_module.build("1.1.0")
    text = build_module.items_to_jsonl(build_module.redact_spans(items))
    assert text.encode("utf-8") == (CANDIDATE / "items.jsonl").read_bytes()


def test_audit_refuses_a_public_view() -> None:
    # answer_overlap reads answer text: the audit must not run on withheld answer points
    script = REPO / "scripts/eval/legacy_audit.py"
    spec = importlib.util.spec_from_file_location("legacy_audit", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(SystemExit, match="answer points are withheld"):
        module.main(
            [
                "--items",
                str(CANDIDATE / "items.jsonl"),
                "--manifest",
                str(CANDIDATE / "manifest.json"),
            ]
        )
