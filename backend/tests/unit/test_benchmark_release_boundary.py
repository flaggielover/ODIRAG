"""Release boundary of the candidate item build (data governance round).

The corpus excerpts have no confirmed redistribution basis, so the build script must not carry
them: evidence spans are anchors (document prefix, offsets, sha256 of the quote) resolved against
the external corpus. These tests pin that structure, the anchor checks, and that the legacy
draft is read only for its id mapping, so a copy without excerpt text gives the same build.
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
PINNED = {
    "1.0.0": "cce39fd529ea8acf87015ad9b00148fdb5addcc30937dc8cb7486fe10d8584ae",
    "1.1.0": "ff9f44540d6e7f36049972d41917837196d9a1a8e0847ba4ab126051a991854f",
}
_HEX64 = re.compile(r"[0-9a-f]{64}")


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
    plain = build_module._plain([build_module.Q("0cc6fb0a", 1, 9, digest)])
    assert plain == [{"document_prefix": "0cc6fb0a", "quote_sha256": digest}]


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
    not (EXTERNAL_TEXTS.exists() and LEGACY_DRAFT.exists()),
    reason="external corpus text or the legacy draft is not present",
)
@pytest.mark.parametrize("version", sorted(PINNED))
def test_anchored_build_reproduces_the_pinned_items(build_module: ModuleType, version: str) -> None:
    items, _ = build_module.build(version)
    if version != "1.0.0":
        items = build_module.redact_spans(items)
    text = build_module.items_to_jsonl(items)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == PINNED[version]
