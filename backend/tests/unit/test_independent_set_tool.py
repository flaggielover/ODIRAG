"""scripts/eval/independent_set.py: IHS isolation checks, sealing and verification.

All items here are synthetic fixtures written for the test; none is evaluation data.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.benchmark.schema import BenchmarkItem, Split

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "eval" / "independent_set.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("independent_set", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


ihs = _load()


def _annotation(name: str, *, points: list[str], verdict: str = "PASS") -> dict[str, Any]:
    return {
        "annotator_id": name,
        "verdict": verdict,
        "should_refuse": False,
        "answer_points": points,
        "evidence_chunk_ids": [],
        "phenomena": ["temporal"],
        "question_type": "temporal",
        "evidence_spans": [{"document_id": "doc-new-1", "start": 0, "end": 4, "quote": "五年有效"}],
    }


def _item(item_id: str, question: str, **overrides: Any) -> BenchmarkItem:
    points = ["有效期五年"]
    data: dict[str, Any] = {
        "item_id": item_id,
        "question": question,
        "split": "dev",
        "provenance": "human_authored",
        "status": "accepted",
        "should_refuse": False,
        "expected_answer_points": points,
        "source_document_ids": ["doc-new-1"],
        "evidence_spans": [{"document_id": "doc-new-1", "start": 0, "end": 4, "quote": "五年有效"}],
        "phenomena": ["temporal"],
        "question_type": "temporal",
        "expected_behavior": "answer",
        "published_on": "2026-10-02",
        "annotations": [
            _annotation("ann-a", points=points),
            _annotation("ann-b", points=points),
        ],
    }
    data.update(overrides)
    return BenchmarkItem.model_validate(data)


def _check(items: list[BenchmarkItem], **kwargs: Any) -> Any:
    report = ihs.Report()
    options: dict[str, Any] = {
        "authors": {item.item_id: "author-x" for item in items},
        "exposed_documents": set(),
        "exposed_questions": [],
        "cutoff": date(2026, 9, 1),
        "near_duplicate": ihs.DEFAULT_NEAR_DUPLICATE,
        "plan": None,
        "final": True,
    }
    options.update(kwargs)
    ihs.check_items(items, report, **options)
    return report


def _checks(report: Any) -> set[str]:
    return {entry["check"] for entry in report.errors}


def test_a_clean_human_authored_item_passes() -> None:
    report = _check([_item("ihs-0001", "这份新办法规定的有效期是几年？")])
    assert report.errors == []


def test_llm_generated_items_are_rejected() -> None:
    item = _item(
        "ihs-0002",
        "这份新办法规定的有效期是几年？",
        provenance="llm_generated",
        status="candidate",
        annotations=[],
    )
    assert "provenance" in _checks(_check([item], final=False))


def test_author_cannot_annotate_their_own_item() -> None:
    item = _item("ihs-0003", "这份新办法规定的有效期是几年？")
    report = _check([item], authors={"ihs-0003": "ANN-A "})  # same person, other spelling
    assert "independence" in _checks(report)


def test_documents_seen_in_development_are_rejected() -> None:
    item = _item("ihs-0004", "这份新办法规定的有效期是几年？")
    assert "document_isolation" in _checks(_check([item], exposed_documents={"doc-new-1"}))


def test_near_duplicate_and_template_leaks_of_development_questions() -> None:
    item = _item("ihs-0005", "《甲办法》规定的有效期是几年？")
    exposed = [("dev.jsonl", "《乙办法》规定的有效期是几年？", "freeform")]
    checks = _checks(_check([item], exposed_questions=exposed))
    assert {"template_leak", "near_duplicate_exposed"} <= checks


def test_shared_template_family_is_rejected() -> None:
    item = _item("ihs-0006", "完全不同的一个问题，关于适用范围？", template_family="tf-validity")
    exposed = [("dev.jsonl", "无关的开发问题", "tf-validity")]
    assert "template_family" in _checks(_check([item], exposed_questions=exposed))


def test_documents_before_the_cutoff_are_rejected() -> None:
    item = _item("ihs-0007", "这份新办法规定的有效期是几年？", published_on="2026-08-31")
    assert "temporal_split" in _checks(_check([item]))


def test_final_check_requires_accepted_items() -> None:
    item = _item("ihs-0008", "这份新办法规定的有效期是几年？", status="candidate", annotations=[])
    assert "status" in _checks(_check([item]))
    assert "status" not in _checks(_check([item], final=False))


def test_strata_shortfall_is_an_error_only_when_final() -> None:
    items = [
        _item(f"ihs-1{index:03d}", f"第{index}个不同问题关于新办法的期限？") for index in range(3)
    ]
    plan = ihs.DEFAULT_PLAN
    assert "strata" in _checks(_check(items, plan=plan, near_duplicate=1.01))
    lenient = _check(items, plan=plan, final=False, near_duplicate=1.01)
    assert "strata" not in _checks(lenient) and lenient.warnings


def test_seal_moves_items_to_test_and_commitment_verifies() -> None:
    items = [
        _item("ihs-0009", "这份新办法规定的有效期是几年？"),
        _item("ihs-0010", "新办法由哪个部门解释？"),
    ]
    sealed, salts = ihs.seal(items)
    assert all(item.split is Split.TEST for item in sealed)
    published = ihs.commitment(sealed, salts)
    assert "这份" not in json.dumps(published, ensure_ascii=False)  # no question text
    assert ihs.verify(sealed, published, salts) == []
    changed = [
        sealed[0].model_copy(update={"expected_answer_points": ["有效期三年"]}),
        sealed[1],
    ]
    assert any("differs" in problem for problem in ihs.verify(changed, published, salts))
    assert any("missing" in problem for problem in ihs.verify(sealed[:1], published, salts))


def test_seal_refuses_non_independent_provenance() -> None:
    item = _item("ihs-0011", "这份新办法规定的有效期是几年？", provenance="legacy_import")
    with pytest.raises(ValueError):
        ihs.seal([item])


def test_cli_template_then_check_round_trip(tmp_path: Path) -> None:
    assert ihs.main(["template", "--out", str(tmp_path)]) == 0
    items = tmp_path / "ihs_authoring_template.jsonl"
    BenchmarkItem.model_validate_json(items.read_text(encoding="utf-8").splitlines()[0])
    code = ihs.main(["check", "--items", str(items), "--no-plan"])
    assert code == 0
    broken = tmp_path / "broken.jsonl"
    broken.write_text('{"item_id": "x"}\n', encoding="utf-8")
    assert ihs.main(["check", "--items", str(broken), "--no-plan"]) == 1
