"""scripts/eval/independent_set.py: IHS isolation checks, sealing and verification.

All items here are synthetic fixtures written for the test; none is evaluation data.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import date, datetime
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


AUTHORED = "2026-10-05T09:00:00+08:00"
ANNOTATED = "2026-10-06T09:00:00+08:00"


def _annotation(name: str, *, points: list[str], verdict: str = "PASS") -> dict[str, Any]:
    return {
        "annotator_id": name,
        "annotated_at": ANNOTATED,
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
        "document_family": "family-new-1",
        "annotations": [
            _annotation("ann-a", points=points),
            _annotation("ann-b", points=points),
        ],
    }
    data.update(overrides)
    return BenchmarkItem.model_validate(data)


def _author(item: BenchmarkItem, name: str = "author-x") -> Any:
    return ihs.Author(name, datetime.fromisoformat(AUTHORED), ihs.question_sha256(item.question))


def _check(items: list[BenchmarkItem], **kwargs: Any) -> Any:
    report = ihs.Report()
    options: dict[str, Any] = {
        "authors": {item.item_id: _author(item) for item in items},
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
    # same person, other spelling
    report = _check([item], authors={"ihs-0003": _author(item, "ANN-A ")})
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


# --- Formal sealing cannot be bypassed (review round 2) ------------------------------


def _write_jsonl(path: Path, rows: list[Any]) -> Path:
    path.write_text(
        "".join(
            (
                row.model_dump_json(exclude_none=True)
                if isinstance(row, BenchmarkItem)
                else json.dumps(row, ensure_ascii=False)
            )
            + "\n"
            for row in rows
        ),
        encoding="utf-8",
    )
    return path


def _formal_inputs(tmp_path: Path, items: list[BenchmarkItem]) -> dict[str, Path]:
    files = {
        "items": _write_jsonl(tmp_path / "items.jsonl", items),
        "authors": _write_jsonl(
            tmp_path / "authors.jsonl",
            [
                {
                    "item_id": item.item_id,
                    "author_id": "author-x",
                    "authored_at": AUTHORED,
                    "question_sha256": ihs.question_sha256(item.question),
                }
                for item in items
            ],
        ),
        "exposed-documents": tmp_path / "docs.txt",
        "exposed-families": tmp_path / "families.txt",
        "exposed-questions": _write_jsonl(
            tmp_path / "dev.jsonl", [{"question": "开发集里的一个旧问题，关于申报材料"}]
        ),
        "protocol": tmp_path / "protocol.md",
    }
    files["exposed-documents"].write_text("doc-dev-1\n", encoding="utf-8")
    files["exposed-families"].write_text("family-dev-1\n", encoding="utf-8")
    files["protocol"].write_text("# protocol v1\n", encoding="utf-8")
    return files


def _final_errors(
    tmp_path: Path,
    items: list[BenchmarkItem],
    *extra: str,
    drop: tuple[str, ...] = (),
    files: dict[str, Path] | None = None,
) -> set[str]:
    files = files or _formal_inputs(tmp_path, items)
    args = argparse.Namespace(
        items=files["items"],
        authors=None if "authors" in drop else files["authors"],
        exposed_documents=(None if "exposed-documents" in drop else files["exposed-documents"]),
        exposed_families=(None if "exposed-families" in drop else files["exposed-families"]),
        exposed_questions=(None if "exposed-questions" in drop else [files["exposed-questions"]]),
        cutoff=None if "cutoff" in drop else "2026-09-01",
        protocol=None if "protocol" in drop else files["protocol"],
        near_duplicate=float(extra[1]) if extra[:1] == ("--near-duplicate",) else 0.6,
        plan=None,
        no_plan="--no-plan" in extra,
    )
    report, _ = ihs._run_check(args, mode="final")
    return {entry["check"] for entry in report.errors}


ITEMS = [_item("ihs-2001", "这份新办法规定的有效期是几年？")]


@pytest.mark.parametrize(
    ("dropped", "check"),
    [
        ("authors", "authors"),
        ("exposed-documents", "document_isolation"),
        ("exposed-families", "family_isolation"),
        ("exposed-questions", "question_isolation"),
        ("cutoff", "temporal_split"),
        ("protocol", "protocol"),
    ],
)
def test_final_mode_requires_every_isolation_input(
    tmp_path: Path, dropped: str, check: str
) -> None:
    assert check in _final_errors(tmp_path, ITEMS, drop=(dropped,))


@pytest.mark.parametrize(
    ("name", "check"),
    [
        ("authors", "authors"),
        ("exposed-documents", "document_isolation"),
        ("exposed-families", "family_isolation"),
        ("exposed-questions", "question_isolation"),
    ],
)
def test_final_mode_rejects_empty_input_files(tmp_path: Path, name: str, check: str) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    files[name].write_text("\n  \n", encoding="utf-8")
    assert check in _final_errors(tmp_path, ITEMS, files=files)


def test_final_mode_rejects_an_empty_item_set(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    files["items"].write_text("\n", encoding="utf-8")
    assert "empty_set" in _final_errors(tmp_path, ITEMS, files=files)


def test_final_mode_refuses_to_skip_the_plan(tmp_path: Path) -> None:
    assert "strata" in _final_errors(tmp_path, ITEMS, "--no-plan")


def test_final_mode_refuses_a_relaxed_near_duplicate_threshold(tmp_path: Path) -> None:
    assert "near_duplicate_exposed" in _final_errors(tmp_path, ITEMS, "--near-duplicate", "0.95")


def test_family_seen_in_development_is_rejected() -> None:
    item = _item("ihs-2002", "这份新办法规定的有效期是几年？", document_family="family-dev-1")
    assert "family_isolation" in _checks(_check([item], exposed_families={"family-dev-1"}))


def test_formal_item_needs_a_document_family() -> None:
    item = _item("ihs-2003", "这份新办法规定的有效期是几年？", document_family=None)
    assert "family_isolation" in _checks(_check([item]))


def test_final_missing_publication_date_is_an_error() -> None:
    item = _item("ihs-2004", "这份新办法规定的有效期是几年？", published_on=None)
    assert "temporal_split" in _checks(_check([item]))
    assert "temporal_split" not in _checks(_check([item], final=False))


def test_duplicate_question_under_two_ids_is_an_identity_conflict() -> None:
    items = [
        _item("ihs-2005", "这份新办法规定的有效期是几年？"),
        _item("ihs-2006", "这份新办法规定的有效期是几年？"),
    ]
    assert "duplicate_question" in _checks(_check(items))


def test_author_registry_conflicts_and_orphans(tmp_path: Path) -> None:
    item = _item("ihs-2007", "这份新办法规定的有效期是几年？")
    registry = _write_jsonl(
        tmp_path / "a.jsonl",
        [
            {"item_id": "ihs-2007", "author_id": "x"},
            {"item_id": "ihs-2007", "author_id": "y"},
        ],
    )
    report = ihs.Report()
    authors = ihs.read_authors(registry, report)
    assert "authors" in _checks(report) and authors["ihs-2007"].author_id == "x"
    orphan = {"ihs-2007": _author(item), "ihs-9999": _author(item)}
    assert "authors" in _checks(_check([item], authors=orphan))


def test_edited_question_invalidates_annotations() -> None:
    item = _item("ihs-2008", "这份新办法规定的有效期是几年？")
    stale = ihs.Author("author-x", datetime.fromisoformat(AUTHORED), ihs.question_sha256("旧题面"))
    assert "stale_annotation" in _checks(_check([item], authors={"ihs-2008": stale}))


def test_annotation_before_registration_is_stale() -> None:
    item = _item("ihs-2009", "这份新办法规定的有效期是几年？")
    late = ihs.Author(
        "author-x",
        datetime.fromisoformat("2026-10-07T09:00:00+08:00"),
        ihs.question_sha256(item.question),
    )
    assert "stale_annotation" in _checks(_check([item], authors={"ihs-2009": late}))


def test_annotation_without_timestamp_is_incomplete() -> None:
    points = ["有效期五年"]
    undated = [
        {**_annotation(name, points=points), "annotated_at": None} for name in ("ann-a", "ann-b")
    ]
    item = _item("ihs-2010", "这份新办法规定的有效期是几年？", annotations=undated)
    assert "annotation_record" in _checks(_check([item]))


def test_registry_without_authoring_fields_is_rejected_when_final() -> None:
    item = _item("ihs-2011", "这份新办法规定的有效期是几年？")
    assert "authors" in _checks(_check([item], authors={"ihs-2011": "author-x"}))
    assert "authors" not in _checks(_check([item], authors={"ihs-2011": "author-x"}, final=False))


def test_dev_mode_stays_flexible() -> None:
    report = _check([], authors={}, final=False, plan=ihs.DEFAULT_PLAN)
    assert report.errors == []


def test_pilot_mode_is_strict_on_people_but_uses_the_pilot_plan() -> None:
    items = [_item("ihs-3001", "这份新办法规定的有效期是几年？")]
    report = _check(items, mode="pilot", plan=ihs.PILOT_PLAN)
    assert "strata" in _checks(report)  # 1 item < 30
    assert "authors" in _checks(_check(items, mode="pilot", authors={}))


def _cli_seal(tmp_path: Path, files: dict[str, Path], tier: str, plan: Path) -> int:
    argv = ["seal", "--tier", tier, "--plan", str(plan), "--cutoff", "2026-09-01"]
    for flag in (
        "authors",
        "exposed-documents",
        "exposed-families",
        "exposed-questions",
        "protocol",
        "items",
    ):
        argv += [f"--{flag}", str(files[flag])]
    argv += [
        "--out",
        str(tmp_path / f"{tier}.sealed.jsonl"),
        "--commitment",
        str(tmp_path / f"{tier}.commitment.json"),
        "--salts",
        str(tmp_path / f"{tier}.salts.json"),
    ]
    return ihs.main(argv)


def _tiny_plan(tmp_path: Path, total: int) -> Path:
    plan = {
        "total": total,
        "question_type": {"temporal": 1},
        "expected_behavior": {"answer": 1},
        "min_distinct_documents": 1,
        "min_multi_document_items": 0,
    }
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def test_seal_binds_protocol_and_inputs_and_verify_detects_swaps(
    tmp_path: Path,
) -> None:
    items = [
        _item("ihs-4001", "这份新办法规定的有效期是几年？"),
        _item("ihs-4002", "新办法由哪个部门负责解释？"),
    ]
    files = _formal_inputs(tmp_path, items)
    plan = _tiny_plan(tmp_path, 2)
    assert _cli_seal(tmp_path, files, "formal", plan) == 0
    published = json.loads((tmp_path / "formal.commitment.json").read_text(encoding="utf-8"))
    assert published["formal_acceptance"] is True and published["tier"] == "formal"
    bindings = published["bindings"]
    assert bindings["protocol"] and bindings["exposed_documents"] and bindings["authors"]
    assert "do not prove" in published["limitations"]
    verify = [
        "verify",
        "--items",
        str(tmp_path / "formal.sealed.jsonl"),
        "--commitment",
        str(tmp_path / "formal.commitment.json"),
        "--salts",
        str(tmp_path / "formal.salts.json"),
    ]
    assert ihs.main([*verify, "--protocol", str(files["protocol"]), "--plan", str(plan)]) == 0
    files["protocol"].write_text("# protocol v2, edited after sealing\n", encoding="utf-8")
    assert ihs.main([*verify, "--protocol", str(files["protocol"])]) == 1


def test_pilot_seal_is_never_formal_acceptance(tmp_path: Path) -> None:
    items = [_item("ihs-5001", "这份新办法规定的有效期是几年？")]
    files = _formal_inputs(tmp_path, items)
    assert _cli_seal(tmp_path, files, "pilot", _tiny_plan(tmp_path, 1)) == 0
    published = json.loads((tmp_path / "pilot.commitment.json").read_text(encoding="utf-8"))
    assert published["tier"] == "pilot" and published["formal_acceptance"] is False


def test_verify_rejects_count_tampering(tmp_path: Path) -> None:
    items = [_item("ihs-6001", "这份新办法规定的有效期是几年？")]
    sealed, salts = ihs.seal(items)
    published = ihs.commitment(sealed, salts)
    published["expected_behavior"] = {"answer": 1, "refuse": 1}
    assert any("expected_behavior" in p for p in ihs.verify(sealed, published, salts))
    assert ihs.verify([], ihs.commitment(sealed, salts), salts)
