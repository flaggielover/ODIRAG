"""PI-0: error handling of scripts/eval/policy_intelligence_offline.py (PI-C1..C5).

All inputs are synthetic and unpinned; no published number is recomputed here.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
REGRESSION_SET = REPO / "data/evaluation/v2/policy_intelligence/regression_dev_v1.jsonl"
ITEMS = REPO / "data/evaluation/v2/candidate_v1_1/items.jsonl"


@pytest.fixture(scope="module")
def offline() -> ModuleType:
    path = REPO / "scripts/eval/policy_intelligence_offline.py"
    spec = importlib.util.spec_from_file_location(
        "policy_intelligence_offline_cli", path
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module
    spec.loader.exec_module(module)
    return module


def _jsonl(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), "utf-8"
    )
    return path


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_TEXT = "《甲办法》\n本办法自2021年3月1日起施行。"


# --- PI-C3 ---------------------------------------------------------------------------


def test_c3_invalid_jsonl_names_file_and_line(
    offline: ModuleType, tmp_path: Path
) -> None:
    path = tmp_path / "items.jsonl"
    path.write_text('{"a": 1}\n\n{"a": \n', encoding="utf-8")
    with pytest.raises(SystemExit, match=r"items\.jsonl:3: invalid JSON"):
        offline.load_jsonl(path)


def test_c3_blank_lines_are_still_skipped(offline: ModuleType, tmp_path: Path) -> None:
    path = tmp_path / "ok.jsonl"
    path.write_text('{"a": 1}\n\n{"a": 2}\n', encoding="utf-8")
    assert offline.load_jsonl(path) == [{"a": 1}, {"a": 2}]


# --- PI-C1 ---------------------------------------------------------------------------


def test_c1_missing_metadata_lists_every_document(
    offline: ModuleType, tmp_path: Path
) -> None:
    corpus = _jsonl(
        tmp_path / "corpus.jsonl",
        [{"document_id": d, "text": _TEXT} for d in ("x1", "x2", "x3")],
    )
    meta = _jsonl(
        tmp_path / "meta.jsonl",
        [{"document_id": "x2", "content_sha256": _sha(_TEXT), "document_kind": None}],
    )
    with pytest.raises(SystemExit, match=r"2 documents have no metadata: x1, x3$"):
        offline.load_documents(corpus, meta)


def test_c1_complete_metadata_still_loads(offline: ModuleType, tmp_path: Path) -> None:
    corpus = _jsonl(tmp_path / "corpus.jsonl", [{"document_id": "x1", "text": _TEXT}])
    meta = _jsonl(
        tmp_path / "meta.jsonl",
        [{"document_id": "x1", "content_sha256": _sha(_TEXT), "title": "甲办法"}],
    )
    (doc,) = offline.load_documents(corpus, meta)
    assert (doc["document_id"], doc["title"], doc["text"]) == ("x1", "甲办法", _TEXT)


def test_c1_hash_mismatch_is_still_refused(offline: ModuleType, tmp_path: Path) -> None:
    corpus = _jsonl(tmp_path / "corpus.jsonl", [{"document_id": "x1", "text": _TEXT}])
    meta = _jsonl(
        tmp_path / "meta.jsonl", [{"document_id": "x1", "content_sha256": "0" * 64}]
    )
    with pytest.raises(SystemExit, match="does not match content_sha256"):
        offline.load_documents(corpus, meta)


# --- PI-C2 ---------------------------------------------------------------------------


def test_c2_document_absent_from_v1_counts_as_added(
    offline: ModuleType, tmp_path: Path
) -> None:
    from app.policy_intelligence.extraction import PolicyFactExtractor

    x = PolicyFactExtractor()
    known = x.extract("old", _TEXT, title="甲办法")
    text = "《乙办法》（国办发〔2020〕1号）\n本办法自2020年3月1日起施行。"
    new = x.extract("new", text, title="乙办法")
    v1 = tmp_path / "v1.json"
    v1.write_text(
        json.dumps({"records": [known.as_dict()]}, default=str), encoding="utf-8"
    )
    result = offline.changes_vs_v1([known, new], v1)
    assert result["counts"]["documents:added"] == 1
    assert result["counts"]["effective_on:added"] == 1
    assert result["counts"]["document_number:added"] == 1
    assert {row["document_id"] for row in result["rows"]} == {"new"}


# --- PI-C5 ---------------------------------------------------------------------------


class _FailsOn:
    name = "fails-on-bad"

    def extract(
        self, document_id: str, text: str, *, title: str = "", kind: Any = None
    ) -> Any:
        if document_id.startswith("bad"):
            raise RuntimeError(f"cannot read {document_id}")
        from app.policy_intelligence.extraction import PolicyFactExtractor

        return PolicyFactExtractor().extract(document_id, text, title=title, kind=kind)


def test_c5_every_failing_document_is_reported(offline: ModuleType) -> None:
    docs = [
        {"document_id": "ok1", "text": _TEXT},
        {"document_id": "bad1", "text": _TEXT},
        {"document_id": "ok2", "text": _TEXT},
        {"document_id": "bad2", "text": _TEXT},
    ]
    records, errors = offline.extract_all(_FailsOn(), docs)
    assert [r.document_id for r in records] == ["ok1", "ok2"]
    assert errors == [
        {"document_id": "bad1", "code": "extraction_failed", "error": "RuntimeError"},
        {"document_id": "bad2", "code": "extraction_failed", "error": "RuntimeError"},
    ]


def _cli_inputs(tmp_path: Path, ids: tuple[str, ...], items: Path = ITEMS) -> list[str]:
    corpus = _jsonl(
        tmp_path / "corpus.jsonl",
        [
            {"document_id": d, "text": _TEXT, "title": "甲办法", "document_kind": None}
            for d in ids
        ],
    )
    return [
        "--corpus",
        str(corpus),
        "--items",
        str(items),
        "--regression-set",
        str(REGRESSION_SET),
        "--allow-unpinned",
        "--out",
        str(tmp_path / "out" / "result.json"),
    ]


def test_c5_extraction_failure_exits_nonzero_and_writes_no_result(
    offline: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(offline, "PolicyFactExtractor", _FailsOn)
    argv = _cli_inputs(tmp_path, ("ok1", "bad1"))
    assert offline.main(argv) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["documents"] == 2
    assert [e["document_id"] for e in report["extraction_errors"]] == ["bad1"]
    assert not (tmp_path / "out" / "result.json").exists()


# --- PI-C4 ---------------------------------------------------------------------------


def _fake_probes(passed: bool) -> Any:
    def run(ctx: Any) -> dict[str, Any]:
        row = {
            "item_id": "p1",
            "pass": passed,
            "expectation_changed_in_v2": False,
            "detail": "synthetic",
        }
        return {"passed": int(passed), "total": 1, "rows": [row]}

    return run


@pytest.mark.parametrize(
    ("flag", "passed", "code"),
    [(False, False, 0), (True, False, 1), (True, True, 0), (False, True, 0)],
)
def test_c4_probe_failure_fails_the_run_only_when_asked(
    offline: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: bool,
    passed: bool,
    code: int,
) -> None:
    monkeypatch.setattr(offline, "run_probes", _fake_probes(passed))
    argv = _cli_inputs(tmp_path, ("ok1",)) + (
        ["--fail-on-probe-failure"] if flag else []
    )
    assert offline.main(argv) == code
    out = capsys.readouterr().out
    assert ("FAIL" if not passed else "PASS") in out
    result = json.loads((tmp_path / "out" / "result.json").read_text(encoding="utf-8"))
    assert "extraction_errors" not in result  # a clean run's output format is unchanged


# --- review round 3: no exception text, stable input errors -------------------------------

_MARKER = "PRIVATE-MARKER-7f3a 张三 身份证 110101"


class _LeakyExtractor:
    name = "leaky"

    def extract(
        self, document_id: str, text: str, *, title: str = "", kind: Any = None
    ) -> Any:
        raise ValueError(f"cannot parse {_MARKER}: {text[:20]}")


def test_extraction_errors_never_carry_the_exception_message(
    offline: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(offline, "PolicyFactExtractor", _LeakyExtractor)
    out_file = tmp_path / "out" / "result.json"
    out_file.parent.mkdir()
    out_file.write_text("previous\n", encoding="utf-8")
    assert offline.main(_cli_inputs(tmp_path, ("doc-1",))) == 1
    out = capsys.readouterr().out
    report = json.loads(out)
    assert report["extraction_errors"] == [
        {"document_id": "doc-1", "code": "extraction_failed", "error": "ValueError"}
    ]
    assert _MARKER not in out and "甲办法" not in out and "PRIVATE" not in out
    assert out_file.read_text(encoding="utf-8") == "previous\n"


def test_empty_items_are_refused_before_any_probe_runs(
    offline: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real run_probes, not a stand-in: an empty items file is a stable error."""

    items = tmp_path / "items.jsonl"
    items.write_text("", encoding="utf-8")
    assert offline.main(_cli_inputs(tmp_path, ("ok1",), items)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report == {"error": "input_unavailable", "problems": ["items: empty"]}
    assert not (tmp_path / "out" / "result.json").exists()


def test_items_without_the_probe_items_are_refused(
    offline: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        json.loads(line)
        for line in ITEMS.read_text(encoding="utf-8").splitlines()
        if line
    ]
    probe_ids = {probe.item_id for probe in offline.PROBES}
    kept = [row for row in rows if row["item_id"] not in probe_ids][:5]
    items = _jsonl(tmp_path / "items.jsonl", kept)
    assert offline.main(_cli_inputs(tmp_path, ("ok1",), items)) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["error"] == "missing_probe_items"
    assert report["item_ids"] == sorted(probe_ids)
    assert not (tmp_path / "out" / "result.json").exists()


def test_run_probes_reports_missing_inputs_instead_of_asserting(
    offline: ModuleType,
) -> None:
    from app.policy_intelligence import PolicyKnowledgeBase
    from app.policy_intelligence.extraction import PolicyFactExtractor

    record = PolicyFactExtractor().extract("ok1", _TEXT, title="甲办法")
    ctx = offline.Context(
        PolicyKnowledgeBase([record]), {"ok1": record}, {"ok1": _TEXT}, {}
    )
    with pytest.raises(offline.InputError) as empty:
        offline.run_probes(ctx)
    assert empty.value.code == "missing_probe_items"
    rows = [
        json.loads(line)
        for line in ITEMS.read_text(encoding="utf-8").splitlines()
        if line
    ]
    ctx.items = {row["item_id"]: row for row in rows}
    with pytest.raises(offline.InputError) as absent:
        offline.run_probes(ctx)  # the probes read documents this corpus does not hold
    assert absent.value.code == "probe_input_missing"
    assert absent.value.detail[0] in {probe.item_id for probe in offline.PROBES}


@pytest.mark.parametrize("role", ["corpus", "items", "regression"])
def test_a_missing_input_file_is_a_stable_error(
    offline: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], role: str
) -> None:
    argv = _cli_inputs(tmp_path, ("ok1",))
    flag = {"corpus": "--corpus", "items": "--items", "regression": "--regression-set"}[
        role
    ]
    argv[argv.index(flag) + 1] = str(tmp_path / "absent.jsonl")
    assert offline.main(argv) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["error"] == "input_unavailable"
    assert report["problems"][0].endswith("not a readable file")
