"""scripts/eval/independent_set.py: IHS isolation checks, sealing and verification.

All items here are synthetic fixtures written for the test; none is evaluation data.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import random
import stat
import sys
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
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
    assert "strata" in _checks(_check(items, plan=plan, near_duplicate=1.0))
    lenient = _check(items, plan=plan, final=False, near_duplicate=1.0)
    assert "strata" not in _checks(lenient) and lenient.warnings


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


# --- Sealing integrity (review round 3) -----------------------------------------------
#
# Positive sealing tests use synthetic sets that meet the real formal (150) and pilot (30)
# plans; a tiny plan is accepted only in dev mode.


def _question(rng: random.Random) -> str:
    return "".join(chr(0x4E00 + rng.randrange(3000)) for _ in range(16)) + "？"


def _span(document: str) -> dict[str, Any]:
    return {"document_id": document, "start": 0, "end": 4, "quote": "五年有效"}


def _generated(item_id: str, question: str, qtype: str, behavior: str, docs: list[str]) -> Any:
    refuse = behavior == "refuse"
    spans = [] if refuse else [_span(doc) for doc in docs]
    points = [] if refuse else ["有效期五年"]
    phenomena = ["unanswerable"] if refuse else ["temporal"]
    annotation = {
        "annotated_at": ANNOTATED,
        "verdict": "PASS",
        "should_refuse": refuse,
        "answer_points": points,
        "evidence_chunk_ids": [],
        "phenomena": phenomena,
        "question_type": qtype,
        "evidence_spans": spans or None,
    }
    return BenchmarkItem.model_validate(
        {
            "item_id": item_id,
            "question": question,
            "split": "dev",
            "provenance": "human_authored",
            "status": "accepted",
            "should_refuse": refuse,
            "expected_answer_points": points,
            "source_document_ids": [] if refuse else docs,
            "evidence_spans": spans or None,
            "phenomena": phenomena,
            "question_type": qtype,
            "expected_behavior": behavior,
            "published_on": "2026-10-02",
            "document_family": f"family-{item_id}",
            "annotations": [
                {**annotation, "annotator_id": "ann-a"},
                {**annotation, "annotator_id": "ann-b"},
            ],
        }
    )


def _plan_set(plan: dict[str, Any], prefix: str = "ihs", seed: int = 7) -> list[BenchmarkItem]:
    """A synthetic set meeting ``plan``: refusals are the unanswerable items."""

    total = plan["total"]
    refusals = max(
        plan["question_type"].get("unanswerable", 0), plan["expected_behavior"].get("refuse", 0)
    )
    types = [t for t, n in plan["question_type"].items() if t != "unanswerable" for _ in range(n)]
    behaviors = [b for b, n in plan["expected_behavior"].items() if b != "refuse" for _ in range(n)]
    answerable = total - refusals
    types += ["fact_lookup"] * (answerable - len(types))
    behaviors += ["answer"] * (answerable - len(behaviors))
    rng = random.Random(seed)
    items = []
    multi = plan["min_multi_document_items"] + 2
    for index in range(total):
        item_id = f"{prefix}-{index:04d}"
        if index < answerable:
            docs = [f"doc-{prefix}-{index}"]
            if index < multi:
                docs.append(f"doc-{prefix}-{index}-b")
            items.append(_generated(item_id, _question(rng), types[index], behaviors[index], docs))
        else:
            items.append(_generated(item_id, _question(rng), "unanswerable", "refuse", []))
    return items


@pytest.fixture(scope="module")
def formal_items() -> list[BenchmarkItem]:
    return _plan_set(ihs.DEFAULT_PLAN)


@pytest.fixture(scope="module")
def pilot_items() -> list[BenchmarkItem]:
    return _plan_set(ihs.PILOT_PLAN, prefix="pilot")


def _write_plan(tmp_path: Path, plan: dict[str, Any], name: str = "plan.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(plan), encoding="utf-8")
    return path


def _tiny_plan(tmp_path: Path, total: int) -> Path:
    plan = {
        "total": total,
        "question_type": {"temporal": 1},
        "expected_behavior": {"answer": 1},
        "min_distinct_documents": 1,
        "min_multi_document_items": 0,
    }
    return _write_plan(tmp_path, plan)


def _outputs(tmp_path: Path, tier: str) -> dict[str, Path]:
    return {
        "out": tmp_path / f"{tier}.sealed.jsonl",
        "commitment": tmp_path / f"{tier}.commitment.json",
        "salts": tmp_path / f"{tier}.salts.json",
    }


def _cli_seal(
    tmp_path: Path,
    files: dict[str, Path],
    tier: str,
    plan: Path | None = None,
    outputs: dict[str, Path] | None = None,
) -> int:
    argv = ["seal", "--tier", tier, "--cutoff", "2026-09-01"]
    if plan is not None:
        argv += ["--plan", str(plan)]
    for flag in (
        "authors",
        "exposed-documents",
        "exposed-families",
        "exposed-questions",
        "protocol",
        "items",
    ):
        argv += [f"--{flag}", str(files[flag])]
    for flag, path in (outputs or _outputs(tmp_path, tier)).items():
        argv += [f"--{flag}", str(path)]
    return ihs.main(argv)


def _verify_argv(tmp_path: Path, tier: str) -> list[str]:
    out = _outputs(tmp_path, tier)
    return [
        "verify",
        "--items",
        str(out["out"]),
        "--commitment",
        str(out["commitment"]),
        "--salts",
        str(out["salts"]),
    ]


def _sealed(tmp_path: Path, items: list[BenchmarkItem], tier: str) -> dict[str, Any]:
    files = _formal_inputs(tmp_path, items)
    assert _cli_seal(tmp_path, files, tier) == 0
    published = json.loads(_outputs(tmp_path, tier)["commitment"].read_text(encoding="utf-8"))
    return {"files": files, "published": published}


def test_formal_seal_of_a_full_set_binds_everything_and_verifies(
    tmp_path: Path, formal_items: list[BenchmarkItem], capsys: pytest.CaptureFixture[str]
) -> None:
    sealed = _sealed(tmp_path, formal_items, "formal")
    published, files = sealed["published"], sealed["files"]
    assert published["items"] == 150
    assert (published["tier"], published["mode"], published["formal_acceptance"]) == (
        "formal",
        "final",
        True,
    )
    assert published["plan"] == ihs.DEFAULT_PLAN
    for name in ihs.REQUIRED_BINDINGS["final"]:
        assert published["bindings"][name], name
    assert "do not prove" in published["limitations"]
    text = json.dumps(published, ensure_ascii=False)
    assert not any(item.item_id in text or item.question in text for item in formal_items)
    digest = published["commitment_sha256"]
    assert f"commitment_sha256={digest}" in capsys.readouterr().out
    verify = _verify_argv(tmp_path, "formal")
    assert ihs.main([*verify, "--protocol", str(files["protocol"])]) == 0
    assert ihs.main([*verify, "--expect-commitment-sha256", digest]) == 0
    assert ihs.main([*verify, "--expect-commitment-sha256", "0" * 64]) == 1
    files["protocol"].write_text("# protocol v2, edited after sealing\n", encoding="utf-8")
    assert ihs.main([*verify, "--protocol", str(files["protocol"])]) == 1


def test_private_outputs_are_owner_only(tmp_path: Path, pilot_items: list[BenchmarkItem]) -> None:
    _sealed(tmp_path, pilot_items, "pilot")
    out = _outputs(tmp_path, "pilot")
    assert stat.S_IMODE(out["out"].stat().st_mode) == 0o600
    assert stat.S_IMODE(out["salts"].stat().st_mode) == 0o600
    assert stat.S_IMODE(out["commitment"].stat().st_mode) == 0o644
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".ihs-")]


def test_pilot_seal_is_never_formal_acceptance(
    tmp_path: Path, pilot_items: list[BenchmarkItem], capsys: pytest.CaptureFixture[str]
) -> None:
    published = _sealed(tmp_path, pilot_items, "pilot")["published"]
    assert (published["tier"], published["mode"], published["formal_acceptance"]) == (
        "pilot",
        "pilot",
        False,
    )
    assert ihs.main(_verify_argv(tmp_path, "pilot")) == 0
    assert "not a formal acceptance result" in capsys.readouterr().out


# P1-1: a small custom plan cannot open the formal tier ---------------------------------


def test_formal_seal_with_a_one_item_plan_is_refused(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    assert _cli_seal(tmp_path, files, "formal", _tiny_plan(tmp_path, 1)) == 1
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())


def test_pilot_seal_with_a_one_item_plan_is_refused(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    assert _cli_seal(tmp_path, files, "pilot", _tiny_plan(tmp_path, 1)) == 1


def test_a_tiny_plan_is_still_allowed_in_dev_mode(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    argv = ["check", "--items", str(files["items"]), "--plan", str(_tiny_plan(tmp_path, 1))]
    assert ihs.main(argv) == 0


def _formal_plan(**changes: Any) -> dict[str, Any]:
    plan = json.loads(json.dumps(ihs.DEFAULT_PLAN))
    for key, value in changes.items():
        dimension, _, name = key.partition("__")
        if name:
            plan[dimension][name] = value
        elif value is None:
            del plan[dimension]
        else:
            plan[dimension] = value
    return plan


@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"total": 99}, "outside 100-200"),
        ({"total": 201}, "outside 100-200"),
        ({"question_type__conflict": 0, "question_type__fact_lookup": 32}, "conflict quota"),
        ({"expected_behavior__refuse": 10, "expected_behavior__answer": 119}, "refuse quota"),
        ({"question_type__fact_lookup": 24}, "sums to 149"),
        ({"min_distinct_documents": 10}, "min_distinct_documents"),
        ({"min_multi_document_items": 1}, "min_multi_document_items"),
        ({"question_type__made_up": 0}, "unknown strata"),
        ({"max_total": 151}, "max_total"),
        ({"min_distinct_documents": None}, "non-negative integer"),
    ],
)
def test_formal_plan_rules(changes: dict[str, Any], fragment: str) -> None:
    plan = _formal_plan(**changes)
    if "question_type__made_up" in changes:
        plan["question_type"].pop("made_up")
        plan["question_type"]["made_up"] = 0
    problems = ihs.validate_plan(plan, "final")
    assert any(fragment in problem for problem in problems), problems


def test_formal_plan_allows_a_documented_adjustment() -> None:
    plan = _formal_plan(**{"question_type__fact_lookup": 28, "question_type__temporal": 19})
    assert ihs.validate_plan(plan, "final") == []
    assert ihs.validate_plan(ihs.DEFAULT_PLAN, "final") == []
    assert ihs.validate_plan(ihs.PILOT_PLAN, "pilot") == []


def test_pilot_plan_cannot_lower_the_pilot_minimums() -> None:
    plan = json.loads(json.dumps(ihs.PILOT_PLAN))
    plan["expected_behavior"]["refuse"] = 2
    assert any("refuse" in problem for problem in ihs.validate_plan(plan, "pilot"))
    plan = {**ihs.PILOT_PLAN, "max_total": 80}
    assert any("max_total" in problem for problem in ihs.validate_plan(plan, "pilot"))


# P1-1: metadata is integrity-checked -----------------------------------------------------


def _tampered(tmp_path: Path, tier: str, change: Any, *, rehash: bool) -> list[str]:
    out = _outputs(tmp_path, tier)
    published = json.loads(out["commitment"].read_text(encoding="utf-8"))
    change(published)
    if rehash:
        published["commitment_sha256"] = ihs.commitment_sha256(published)
    items = [
        BenchmarkItem.model_validate_json(line)
        for line in out["out"].read_text(encoding="utf-8").splitlines()
    ]
    salts = json.loads(out["salts"].read_text(encoding="utf-8"))
    return list(ihs.verify(items, published, salts))


def _promote(published: dict[str, Any]) -> None:
    published["tier"], published["formal_acceptance"] = "formal", True


def _set_cutoff(published: dict[str, Any]) -> None:
    published["bindings"]["cutoff"] = "2020-01-01"


def _drop_protocol(published: dict[str, Any]) -> None:
    published["bindings"].pop("protocol")


def _lower_quota(published: dict[str, Any]) -> None:
    published["plan"]["expected_behavior"]["refuse"] = 1


@pytest.mark.parametrize("rehash", [False, True])
def test_pilot_cannot_be_relabelled_formal(
    tmp_path: Path, pilot_items: list[BenchmarkItem], rehash: bool
) -> None:
    _sealed(tmp_path, pilot_items, "pilot")
    problems = _tampered(tmp_path, "pilot", _promote, rehash=rehash)
    assert problems
    assert rehash or any("commitment_sha256" in p for p in problems)
    if rehash:  # recomputing the digest does not make the record consistent
        assert any("requires mode final" in p for p in problems)


@pytest.mark.parametrize("change", [_set_cutoff, _drop_protocol, _lower_quota])
@pytest.mark.parametrize("rehash", [False, True])
def test_formal_metadata_changes_are_caught(
    tmp_path: Path, formal_items: list[BenchmarkItem], change: Any, rehash: bool
) -> None:
    sealed = _sealed(tmp_path, formal_items, "formal")
    original = sealed["published"]["commitment_sha256"]
    problems = _tampered(tmp_path, "formal", change, rehash=rehash)
    if change is _set_cutoff and rehash:
        # A consistent rewrite of a free field is only caught against the recorded digest.
        assert problems == []
        out = _outputs(tmp_path, "formal")
        published = json.loads(out["commitment"].read_text(encoding="utf-8"))
        change(published)
        published["commitment_sha256"] = ihs.commitment_sha256(published)
        salts = json.loads(out["salts"].read_text(encoding="utf-8"))
        items = [
            BenchmarkItem.model_validate_json(line)
            for line in out["out"].read_text(encoding="utf-8").splitlines()
        ]
        recorded = ihs.verify(items, published, salts, expected_commitment=original)
        assert recorded == ["commitment is not the independently recorded one"]
    else:
        assert problems


def test_verify_rejects_count_tampering(tmp_path: Path, pilot_items: list[BenchmarkItem]) -> None:
    _sealed(tmp_path, pilot_items, "pilot")

    def recount(published: dict[str, Any]) -> None:
        published["expected_behavior"]["answer"] += 1

    for rehash in (False, True):
        assert any(
            "expected_behavior" in p for p in _tampered(tmp_path, "pilot", recount, rehash=rehash)
        )


def test_verify_detects_changed_and_missing_items(
    tmp_path: Path, pilot_items: list[BenchmarkItem]
) -> None:
    _sealed(tmp_path, pilot_items, "pilot")
    out = _outputs(tmp_path, "pilot")
    published = json.loads(out["commitment"].read_text(encoding="utf-8"))
    salts = json.loads(out["salts"].read_text(encoding="utf-8"))
    sealed = [
        BenchmarkItem.model_validate_json(line)
        for line in out["out"].read_text(encoding="utf-8").splitlines()
    ]
    assert all(item.split is Split.TEST for item in sealed)
    assert ihs.verify(sealed, published, salts) == []
    changed = [sealed[0].model_copy(update={"expected_answer_points": ["有效期三年"]}), *sealed[1:]]
    assert any("content differs" in p for p in ihs.verify(changed, published, salts))
    assert any("committed items are missing" in p for p in ihs.verify(sealed[1:], published, salts))
    assert ihs.verify([], published, salts)


# P1-2: incomplete isolation inputs fail ----------------------------------------------------


def test_blank_protocol_is_refused(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    files["protocol"].write_text("  \n\n", encoding="utf-8")
    assert "protocol" in _final_errors(tmp_path, ITEMS, files=files)


@pytest.mark.parametrize(
    "bad_line",
    [
        '{"question": "开发集里的第二个旧问题',
        '{"text": "没有 question 字段"}',
        '"只是字符串"',
        "[1]",
    ],
)
def test_a_damaged_development_question_list_fails_with_file_and_line(
    tmp_path: Path, bad_line: str
) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    with files["exposed-questions"].open("a", encoding="utf-8") as handle:
        handle.write(bad_line + "\n")
    report = ihs.Report()
    ihs.read_exposed_questions([files["exposed-questions"]], report, strict=True)
    (error,) = report.errors
    assert error["check"] == "question_isolation"
    assert error["message"].startswith("dev.jsonl:2:")
    assert "问题" not in error["message"] and "字段" not in error["message"]
    assert "question_isolation" in _final_errors(tmp_path, ITEMS, files=files)
    lenient = ihs.Report()
    ihs.read_exposed_questions([files["exposed-questions"]], lenient)
    assert lenient.errors == [] and lenient.warnings


def test_damaged_inputs_produce_no_artifacts(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    with files["exposed-questions"].open("a", encoding="utf-8") as handle:
        handle.write('{"question": "截断\n')
    assert _cli_seal(tmp_path, files, "pilot") == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["items.jsonl", "authors.jsonl", "docs.txt", "families.txt", "dev.jsonl", "protocol.md"]
    )


def test_unreadable_plan_is_an_error_not_a_traceback(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    plan = tmp_path / "plan.json"
    plan.write_text("{not json", encoding="utf-8")
    assert _cli_seal(tmp_path, files, "formal", plan) == 1


# P2: outputs -------------------------------------------------------------------------------


def test_outputs_must_be_distinct_new_and_not_inputs(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    same = tmp_path / "same.json"
    problems = ihs.output_problems([tmp_path / "a", same, same], [files["items"]])
    assert any("three different files" in p for p in problems)
    problems = ihs.output_problems(
        [files["items"], tmp_path / "b", tmp_path / "c"], [files["items"]]
    )
    assert any("is also an input" in p for p in problems)
    problems = ihs.output_problems([tmp_path / "missing" / "a", tmp_path / "b", tmp_path / "c"], [])
    assert any("not writable" in p for p in problems)
    (tmp_path / "b").write_text("x", encoding="utf-8")
    assert any("exists" in p for p in ihs.output_problems([tmp_path / "b"], []))


def test_salts_and_commitment_on_one_path_are_refused(
    tmp_path: Path, pilot_items: list[BenchmarkItem]
) -> None:
    files = _formal_inputs(tmp_path, pilot_items)
    target = tmp_path / "one.json"
    outputs = {"out": tmp_path / "s.jsonl", "commitment": target, "salts": target}
    assert _cli_seal(tmp_path, files, "pilot", outputs=outputs) == 1
    assert not target.exists() and not (tmp_path / "s.jsonl").exists()


def test_a_failed_write_leaves_nothing_behind(
    tmp_path: Path, pilot_items: list[BenchmarkItem], monkeypatch: pytest.MonkeyPatch
) -> None:
    files = _formal_inputs(tmp_path, pilot_items)
    before = set(tmp_path.iterdir())
    real_link = os.link
    calls: list[str] = []

    def flaky(source: Any, target: Any) -> None:
        calls.append(str(target))
        if len(calls) == 3:
            raise OSError("disk full")
        real_link(source, target)

    monkeypatch.setattr(ihs.os, "link", flaky)
    assert _cli_seal(tmp_path, files, "pilot") == 1
    assert len(calls) == 3
    assert set(tmp_path.iterdir()) == before


def test_free_text_item_ids_stay_out_of_the_public_commitment(
    tmp_path: Path, pilot_items: list[BenchmarkItem]
) -> None:
    renamed = [
        item.model_copy(update={"item_id": f"zhang.san:subsidy-question-{index:03d}"})
        for index, item in enumerate(pilot_items)
    ]
    renamed = [BenchmarkItem.model_validate(item.model_dump()) for item in renamed]
    published = _sealed(tmp_path, renamed, "pilot")["published"]
    assert "zhang.san" not in json.dumps(published, ensure_ascii=False)
    assert ihs.main(_verify_argv(tmp_path, "pilot")) == 0


# Round 4 (Codex 7697905016) P1-A: one size rule for check, seal and verify ----------------


def _sized_plan(total: int) -> dict[str, Any]:
    """A valid formal plan for ``total`` items: the default quotas scaled down, the remainder
    on fact_lookup / answer, unanswerable == refuse so both dimensions add up."""

    scale = total / ihs.DEFAULT_PLAN["total"]
    plan: dict[str, Any] = {
        "total": total,
        "min_distinct_documents": -(-ihs.DEFAULT_PLAN["min_distinct_documents"] * total // 150),
        "min_multi_document_items": -(-ihs.DEFAULT_PLAN["min_multi_document_items"] * total // 150),
    }
    refuse = round(ihs.DEFAULT_PLAN["expected_behavior"]["refuse"] * scale)
    for dimension, sink, pinned in (
        ("question_type", "fact_lookup", "unanswerable"),
        ("expected_behavior", "answer", "refuse"),
    ):
        quotas = {name: round(value * scale) for name, value in ihs.DEFAULT_PLAN[dimension].items()}
        quotas[pinned] = refuse
        quotas[sink] += total - sum(quotas.values())
        plan[dimension] = quotas
    assert ihs.validate_plan(plan, "final") == [], ihs.validate_plan(plan, "final")
    return plan


def _seal_sized(
    tmp_path: Path, items: list[BenchmarkItem], plan: dict[str, Any] | None
) -> tuple[int, dict[str, Path], Path | None]:
    files = _formal_inputs(tmp_path, items)
    plan_path = None if plan is None else _write_plan(tmp_path, plan)
    return _cli_seal(tmp_path, files, "formal", plan_path), files, plan_path


@pytest.mark.parametrize("total", [100, 150, 200])
def test_formal_sets_of_an_approved_size_seal_and_verify(tmp_path: Path, total: int) -> None:
    plan = _sized_plan(total)
    items = _plan_set(plan, prefix=f"size{total}", seed=total)
    assert len(items) == total
    code, files, plan_path = _seal_sized(tmp_path, items, plan)
    assert code == 0
    published = json.loads(_outputs(tmp_path, "formal")["commitment"].read_text("utf-8"))
    assert (published["items"], published["formal_acceptance"]) == (total, True)
    verify = _verify_argv(tmp_path, "formal")
    argv = [*verify, "--protocol", str(files["protocol"]), "--plan", str(plan_path)]
    assert ihs.main([*argv, "--expect-commitment-sha256", published["commitment_sha256"]]) == 0


def test_formal_set_of_99_items_is_refused(tmp_path: Path) -> None:
    plan = _sized_plan(100)
    items = _plan_set(plan, prefix="short", seed=99)
    short = [item for item in items if item.expected_behavior.value == "answer"][1:]
    short += [item for item in items if item.expected_behavior.value != "answer"]
    assert len(short) == 99
    code, _, _ = _seal_sized(tmp_path, short, plan)
    assert code == 1
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())
    plan99 = {**plan, "total": 99}
    assert any("outside 100-200" in p for p in ihs.validate_plan(plan99, "final"))


@pytest.mark.parametrize("plan_total", [None, 200])
def test_formal_set_of_201_items_is_refused_before_anything_is_written(
    tmp_path: Path, plan_total: int | None
) -> None:
    base = _plan_set(ihs.DEFAULT_PLAN, prefix="SYNTHETIC-IDENTITY", seed=22)
    extra = _plan_set(ihs.DEFAULT_PLAN, prefix="more", seed=455)[:51]
    items = base + extra
    assert len(items) == 201
    plan = None if plan_total is None else _sized_plan(plan_total)
    code, files, plan_path = _seal_sized(tmp_path, items, plan)
    assert code == 1
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())
    argv = ["check", "--final", "--cutoff", "2026-09-01"]
    for flag in ("items", "authors", "exposed-documents", "exposed-families", "protocol"):
        argv += [f"--{flag}", str(files[flag])]
    argv += ["--exposed-questions", str(files["exposed-questions"])]
    if plan_path is not None:
        argv += ["--plan", str(plan_path)]
    assert ihs.main(argv) == 1


@pytest.mark.parametrize(
    ("mode", "plan", "count", "ok"),
    [
        ("final", "100", 99, False),
        ("final", "100", 100, True),
        ("final", "100", 200, True),
        ("final", "100", 201, False),
        ("final", "150", 149, False),
        ("final", "150", 201, False),
        ("pilot", "pilot", 29, False),
        ("pilot", "pilot", 30, True),
        ("pilot", "pilot", 50, True),
        ("pilot", "pilot", 51, False),
    ],
)
def test_seal_and_verify_share_the_size_rule(mode: str, plan: str, count: int, ok: bool) -> None:
    chosen = {"100": _sized_plan(100), "150": ihs.DEFAULT_PLAN, "pilot": ihs.PILOT_PLAN}[plan]
    assert (ihs.size_problems(count, chosen, mode) == []) is ok
    published = {"items": count, "question_type": {}, "expected_behavior": {}}
    sizes = [p for p in ihs._quota_problems(published, chosen, mode) if "items" in p]
    assert (sizes == []) is ok


# Round 4 P1-B: thresholds are finite and in range everywhere ------------------------------


@pytest.mark.parametrize(
    "value",
    ["nan", "NaN", "inf", "-inf", "Infinity", "-Infinity", "1e309", "1.5", "-0.1", "0", "x"],
)
@pytest.mark.parametrize("command", ["seal", "check"])
def test_cli_refuses_a_non_finite_or_out_of_range_threshold(
    tmp_path: Path, pilot_items: list[BenchmarkItem], value: str, command: str
) -> None:
    files = _formal_inputs(tmp_path, pilot_items)
    if command == "seal":
        argv = ["seal", "--tier", "pilot"]
        for flag, path in _outputs(tmp_path, "pilot").items():
            argv += [f"--{flag}", str(path)]
    else:
        argv = ["check", "--mode", "pilot"]
    for flag in ("items", "authors", "exposed-documents", "exposed-questions"):
        argv += [f"--{flag}", str(files[flag])]
    with pytest.raises(SystemExit) as raised:
        ihs.main([*argv, "--near-duplicate", value])
    assert raised.value.code == 2
    assert not any(path.exists() for path in _outputs(tmp_path, "pilot").values())


def test_nan_cannot_disable_the_exposed_near_duplicate_check(
    tmp_path: Path, formal_items: list[BenchmarkItem]
) -> None:
    files = _formal_inputs(tmp_path, formal_items)
    _write_jsonl(files["exposed-questions"], [{"question": formal_items[0].question + "啊"}])
    assert _cli_seal(tmp_path, files, "formal") == 1
    argv = ["seal", "--tier", "formal", "--cutoff", "2026-09-01", "--near-duplicate", "nan"]
    for flag in ("authors", "exposed-documents", "exposed-families", "exposed-questions"):
        argv += [f"--{flag}", str(files[flag])]
    argv += ["--protocol", str(files["protocol"]), "--items", str(files["items"])]
    for flag, path in _outputs(tmp_path, "formal").items():
        argv += [f"--{flag}", str(path)]
    with pytest.raises(SystemExit):
        ihs.main(argv)
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1.0, 0.0, 2.0, True, "0.5"])
def test_check_items_refuses_an_invalid_threshold(value: Any) -> None:
    with pytest.raises(ValueError):
        _check([_item("ihs-3001", "这份新办法规定的有效期是几年？")], near_duplicate=value)


@pytest.mark.parametrize(
    "raw",
    [
        '{"total": NaN}',
        '{"total": Infinity}',
        '{"total": 150.0}',
        '{"total": 1e309}',
        '{"total": true}',
    ],
)
def test_plan_files_must_be_strict_finite_integers(tmp_path: Path, raw: str) -> None:
    plan = json.loads(json.dumps(ihs.DEFAULT_PLAN))
    text = json.dumps(plan).replace('"total": 150', raw[1:-1], 1)
    path = tmp_path / "plan.json"
    path.write_text(text, encoding="utf-8")
    report = ihs.Report()
    assert ihs.load_plan(path, "final", report) is None and report.errors


def _strict(text: str) -> Any:
    def refuse(token: str) -> Any:
        raise ValueError(token)

    return json.loads(text, parse_constant=refuse)


def test_outputs_are_strict_json(tmp_path: Path, pilot_items: list[BenchmarkItem]) -> None:
    _sealed(tmp_path, pilot_items, "pilot")
    out = _outputs(tmp_path, "pilot")
    _strict(out["commitment"].read_text("utf-8"))
    _strict(out["salts"].read_text("utf-8"))


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e309"])
def test_verify_refuses_a_non_finite_commitment_file(
    tmp_path: Path, formal_items: list[BenchmarkItem], value: str
) -> None:
    _sealed(tmp_path, formal_items, "formal")
    path = _outputs(tmp_path, "formal")["commitment"]
    text = path.read_text("utf-8")
    assert '"near_duplicate": 0.6' in text
    path.write_text(text.replace('"near_duplicate": 0.6', f'"near_duplicate": {value}'), "utf-8")
    assert ihs.main(_verify_argv(tmp_path, "formal")) == 1


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -0.5, 0.0, 0.7, True, "0.5", None])
def test_verify_refuses_an_invalid_bound_threshold(
    tmp_path: Path, formal_items: list[BenchmarkItem], value: Any
) -> None:
    _sealed(tmp_path, formal_items, "formal")

    def change(published: dict[str, Any]) -> None:
        published["bindings"]["near_duplicate"] = value

    finite = not isinstance(value, float) or (value == value and abs(value) != float("inf"))
    problems = _tampered(tmp_path, "formal", change, rehash=finite)
    assert any("near_duplicate" in p for p in problems), problems


def test_commitment_generation_refuses_non_finite_bindings(
    pilot_items: list[BenchmarkItem],
) -> None:
    sealed, salts = ihs.seal(pilot_items)
    bindings = {"mode": "pilot", "near_duplicate": float("nan")}
    with pytest.raises(ValueError):
        ihs.commitment(sealed, salts, tier="pilot", bindings=bindings, plan=ihs.PILOT_PLAN)


# Round 4 P1-C: the public commitment carries validated fields only ------------------------


MARKER = "SYNTHETIC-REVIEWER-NOTE-7f3a"


@pytest.mark.parametrize("tier", ["formal", "pilot"])
def test_a_plan_with_an_undeclared_field_is_refused(
    tmp_path: Path,
    formal_items: list[BenchmarkItem],
    pilot_items: list[BenchmarkItem],
    tier: str,
) -> None:
    items = formal_items if tier == "formal" else pilot_items
    files = _formal_inputs(tmp_path, items)
    base = ihs.DEFAULT_PLAN if tier == "formal" else ihs.PILOT_PLAN
    plan = _write_plan(tmp_path, {**base, "reviewer_note": MARKER})
    assert _cli_seal(tmp_path, files, tier, plan) == 1
    assert not any(path.exists() for path in _outputs(tmp_path, tier).values())
    for path in tmp_path.iterdir():
        if path.name not in {"plan.json"}:
            assert MARKER not in path.read_text("utf-8", errors="ignore")


@pytest.mark.parametrize("mode", ["dev", "pilot", "final"])
def test_plan_strata_names_must_be_declared(mode: str) -> None:
    base = {"dev": ihs.DEFAULT_PLAN, "pilot": ihs.PILOT_PLAN, "final": ihs.DEFAULT_PLAN}[mode]
    plan = json.loads(json.dumps(base))
    plan["question_type"][f"{MARKER} 张三 13800000000"] = 0
    assert any("unknown" in p for p in ihs.validate_plan(plan, mode))
    plan = {**json.loads(json.dumps(base)), "contact": "someone@example.org"}
    assert any("unknown plan field" in p for p in ihs.validate_plan(plan, mode))


def test_public_plan_is_a_validated_numeric_projection() -> None:
    projected = ihs.public_plan(ihs.DEFAULT_PLAN)
    assert projected == ihs.DEFAULT_PLAN and projected is not ihs.DEFAULT_PLAN
    with pytest.raises(ValueError):
        ihs.public_plan({**ihs.DEFAULT_PLAN, "reviewer_note": MARKER})


def test_commitment_api_never_publishes_an_unvalidated_plan(
    pilot_items: list[BenchmarkItem],
) -> None:
    sealed, salts = ihs.seal(pilot_items)
    bindings = {"mode": "pilot", "near_duplicate": 0.6}
    plan = {**ihs.PILOT_PLAN, "reviewer_note": MARKER}
    with pytest.raises(ValueError):
        ihs.commitment(sealed, salts, tier="pilot", bindings=bindings, plan=plan)


def test_commitment_has_exactly_the_declared_fields(
    tmp_path: Path, formal_items: list[BenchmarkItem]
) -> None:
    published = _sealed(tmp_path, formal_items, "formal")["published"]
    assert set(published) == ihs.COMMITMENT_FIELDS
    assert set(published["bindings"]) <= ihs.BINDING_FIELDS
    assert set(published["plan"]) <= ihs.PLAN_FIELDS


def _add_note(published: dict[str, Any]) -> None:
    published["reviewer_note"] = MARKER


def _add_binding_note(published: dict[str, Any]) -> None:
    published["bindings"]["reviewer_note"] = MARKER


def _add_plan_note(published: dict[str, Any]) -> None:
    published["plan"]["reviewer_note"] = MARKER
    published["bindings"]["plan_sha256"] = ihs.plan_sha256(published["plan"])


def _edit_limitations(published: dict[str, Any]) -> None:
    published["limitations"] = f"Proves reviewer identity. {MARKER}"


@pytest.mark.parametrize(
    "change", [_add_note, _add_binding_note, _add_plan_note, _edit_limitations]
)
def test_verify_rejects_undeclared_commitment_content(
    tmp_path: Path, formal_items: list[BenchmarkItem], change: Any
) -> None:
    _sealed(tmp_path, formal_items, "formal")
    assert _tampered(tmp_path, "formal", change, rehash=True)


# Round 4 P2: every bound digest has the right type, count and format ----------------------


def _binding(name: str, value: Any) -> Any:
    def change(published: dict[str, Any]) -> None:
        published["bindings"][name] = value

    return change


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("protocol", [""]),
        ("protocol", []),
        ("protocol", "a" * 64),
        ("protocol", ["A" * 64]),
        ("protocol", ["a" * 63]),
        ("protocol", ["a" * 64, "b" * 64]),
        ("protocol", [None]),
        ("authors", ["not-a-digest"]),
        ("exposed_questions", []),
        ("exposed_questions", ["a" * 64, ""]),
        ("tool_sha256", "x" * 64),
        ("tool_sha256", ["a" * 64]),
        ("plan_sha256", 123),
    ],
)
def test_verify_checks_each_bound_digest(
    tmp_path: Path, formal_items: list[BenchmarkItem], name: str, value: Any
) -> None:
    _sealed(tmp_path, formal_items, "formal")
    problems = _tampered(tmp_path, "formal", _binding(name, value), rehash=True)
    assert any(name in p for p in problems), problems


def test_verify_checks_item_digest_formats(
    tmp_path: Path, pilot_items: list[BenchmarkItem]
) -> None:
    _sealed(tmp_path, pilot_items, "pilot")

    def change(published: dict[str, Any]) -> None:
        published["item_sha256"][f"{MARKER}"] = "0" * 64

    assert _tampered(tmp_path, "pilot", change, rehash=True)


def test_verify_checks_the_salts_file(tmp_path: Path, pilot_items: list[BenchmarkItem]) -> None:
    _sealed(tmp_path, pilot_items, "pilot")
    out = _outputs(tmp_path, "pilot")
    salts = json.loads(out["salts"].read_text("utf-8"))
    first = next(iter(salts))
    out["salts"].write_text(json.dumps({**salts, first: ""}), "utf-8")
    assert ihs.main(_verify_argv(tmp_path, "pilot")) == 1
    out["salts"].write_text("[]", "utf-8")
    assert ihs.main(_verify_argv(tmp_path, "pilot")) == 1


# Round 5 (Codex 7861166787) P1-A: one strict contract for every JSON / JSONL input --------

PRIVATE = "PRIVATE-MARKER"


@pytest.fixture(scope="module")
def sized100() -> tuple[dict[str, Any], list[BenchmarkItem]]:
    plan = _sized_plan(100)
    return plan, _plan_set(plan, prefix=PRIVATE, seed=968)


def _rewrite_first(path: Path, change: Any) -> None:
    lines = path.read_text("utf-8").splitlines()
    lines[0] = change(lines[0])
    path.write_text("\n".join(lines) + "\n", "utf-8")


def _check_final_argv(files: dict[str, Path], plan: Path) -> list[str]:
    argv = ["check", "--final", "--cutoff", "2026-09-01", "--plan", str(plan)]
    for flag in ("items", "authors", "exposed-documents", "exposed-families", "protocol"):
        argv += [f"--{flag}", str(files[flag])]
    return [*argv, "--exposed-questions", str(files["exposed-questions"])]


def _replace_value(key: str, token: str) -> Any:
    def change(line: str) -> str:
        row = json.loads(line)
        row[key] = "@@TOKEN@@"
        return json.dumps(row, ensure_ascii=False).replace('"@@TOKEN@@"', token)

    return change


INPUT_CASES = [
    *[("authors", _replace_value("author_id", t)) for t in ("NaN", "Infinity", "1e309")],
    ("authors", _replace_value("author_id", "123")),  # no implicit str()
    ("authors", _replace_value("author_id", "true")),
    ("authors", _replace_value("item_id", "42")),
    ("authors", _replace_value("phone", '"13800000000"')),  # undeclared field
    ("authors", _replace_value("question_sha256", '"not-a-digest"')),
    *[
        ("exposed-questions", _replace_value("diagnostic", t))
        for t in ("NaN", "-Infinity", "1e309", "9007199254740993")
    ],
    ("exposed-questions", _replace_value("template_family", "7")),
    *[
        ("items", _replace_value("legacy", t))
        for t in ('{"num": NaN}', '{"deep": [{"x": Infinity}]}', '{"n": 1e309}')
    ],
]


@pytest.mark.parametrize(("name", "change"), INPUT_CASES)
def test_non_standard_or_mistyped_input_never_reaches_a_formal_seal(
    tmp_path: Path, sized100: tuple[dict[str, Any], list[BenchmarkItem]], name: str, change: Any
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    _rewrite_first(files[name], change)
    assert ihs.main(_check_final_argv(files, plan_path)) == 1
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 1
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".ihs-")]


def test_the_untouched_100_item_control_seals(
    tmp_path: Path, sized100: tuple[dict[str, Any], list[BenchmarkItem]]
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    assert ihs.main(_check_final_argv(files, plan_path)) == 0
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 0


@pytest.mark.parametrize("token", ["NaN", "Infinity", "1e309"])
def test_verify_refuses_a_sealed_file_edited_to_hold_non_finite_values(
    tmp_path: Path, sized100: tuple[dict[str, Any], list[BenchmarkItem]], token: str
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 0
    out = _outputs(tmp_path, "formal")
    digest = json.loads(out["commitment"].read_text("utf-8"))["commitment_sha256"]
    _rewrite_first(out["out"], _replace_value("legacy", '{"num": ' + token + "}"))
    argv = [*_verify_argv(tmp_path, "formal"), "--expect-commitment-sha256", digest]
    assert ihs.main(argv) == 1


def test_dev_mode_warns_on_a_non_standard_exposed_line(tmp_path: Path) -> None:
    files = _formal_inputs(tmp_path, ITEMS)
    with files["exposed-questions"].open("a", encoding="utf-8") as handle:
        handle.write('{"question": "第二个开发问题", "x": NaN}\n')
    report = ihs.Report()
    rows = ihs.read_exposed_questions([files["exposed-questions"]], report)
    assert len(rows) == 1 and report.warnings and not report.errors
    assert "第二个" not in json.dumps(report.warnings, ensure_ascii=False)


def _nan_item() -> BenchmarkItem:
    item = _item("ihs-4001", "这份新办法规定的有效期是几年？")
    return item.model_copy(update={"legacy": {"num": float("nan")}})


def test_python_api_applies_the_same_numeric_contract(tmp_path: Path) -> None:
    item = _nan_item()
    report = _check([item])
    assert "json" in _checks(report)
    with pytest.raises(ValueError):
        ihs.seal([item])
    report = ihs.Report()
    ihs.check_items(
        ITEMS,
        report,
        authors={ITEMS[0].item_id: 123},  # type: ignore[dict-item]
        exposed_documents=set(),
        exposed_questions=[("dev", 5, "f")],  # type: ignore[list-item]
        cutoff=None,
        near_duplicate=0.6,
        plan=None,
    )
    assert "inputs" in _checks(report)


# Round 5 P1-B: the commitment constructor returns nothing verify would reject ------------


@pytest.fixture(scope="module")
def formal_parts(
    tmp_path_factory: pytest.TempPathFactory, formal_items: list[BenchmarkItem]
) -> dict[str, Any]:
    published = _sealed(tmp_path_factory.mktemp("parts"), formal_items, "formal")["published"]
    sealed, salts = ihs.seal(formal_items)
    return {"bindings": published["bindings"], "sealed": sealed, "salts": salts}


def _build(parts: dict[str, Any], **changes: Any) -> dict[str, Any]:
    bindings = {**parts["bindings"], **changes.pop("bindings", {})}
    for name in changes.pop("drop", ()):
        bindings.pop(name)
    return ihs.commitment(
        changes.pop("items", parts["sealed"]),
        parts["salts"],
        tier=changes.pop("tier", "formal"),
        bindings=bindings,
        plan=changes.pop("plan", ihs.DEFAULT_PLAN),
    )


def test_a_valid_api_commitment_is_returned_and_verifies(formal_parts: dict[str, Any]) -> None:
    published = _build(formal_parts)
    assert published["formal_acceptance"] is True
    assert ihs.verify(formal_parts["sealed"], published, formal_parts["salts"]) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"bindings": {"authors": [f"{PRIVATE}-0000"]}},
        {"bindings": {"exposed_documents": ["张三 13800000000"]}},
        {"bindings": {"protocol": ["a" * 64, "b" * 64]}},
        {"bindings": {"tool_sha256": "author: 张三"}},
        {"bindings": {"near_duplicate": 0.8}},
        {"bindings": {"near_duplicate": 10**320}},
        {"bindings": {"near_duplicate": float("nan")}},
        {"bindings": {"cutoff": "someday"}},
        {"bindings": {"mode": "pilot"}},
        {"bindings": {"reviewer": "张三"}},
        {"drop": ("protocol",)},
        {"drop": ("exposed_families",)},
        {"plan": {**ihs.DEFAULT_PLAN, "reviewer_note": PRIVATE}},
        {"plan": json.loads(json.dumps(ihs.PILOT_PLAN))},
        {"tier": "pilot"},
        {"tier": ["formal"]},
    ],
)
def test_the_api_constructor_refuses_what_verify_would_reject(
    formal_parts: dict[str, Any], changes: dict[str, Any]
) -> None:
    with pytest.raises(ValueError) as refused:
        _build(formal_parts, **dict(changes))
    assert PRIVATE not in str(refused.value) and "13800000000" not in str(refused.value)


def test_the_api_constructor_refuses_an_out_of_range_set(
    formal_parts: dict[str, Any],
) -> None:
    with pytest.raises(ValueError):
        _build(formal_parts, items=formal_parts["sealed"][:99])


def test_the_api_constructor_refuses_non_finite_items(formal_parts: dict[str, Any]) -> None:
    sealed = list(formal_parts["sealed"])
    sealed[0] = sealed[0].model_copy(update={"legacy": {"num": float("inf")}})
    with pytest.raises(ValueError):
        _build(formal_parts, items=sealed)


# Round 5 P2: malformed field types are reported, never raised -----------------------------

WRONG = [[], {}, "x", 10**320, None, True, -1, 1.5]


@pytest.mark.parametrize("value", WRONG, ids=[repr(v)[:12] for v in WRONG])
@pytest.mark.parametrize(
    "field",
    [
        "tier",
        "mode",
        "formal_acceptance",
        "items",
        "plan",
        "bindings",
        "question_type",
        "expected_behavior",
        "item_sha256",
        "set_sha256",
        "limitations",
        "bindings.near_duplicate",
        "bindings.cutoff",
        "bindings.mode",
        "bindings.protocol",
        "bindings.exposed_questions",
        "plan.total",
        "plan.question_type",
    ],
)
def test_verify_reports_malformed_types_without_a_traceback(
    tmp_path: Path, pilot_items: list[BenchmarkItem], field: str, value: Any
) -> None:
    _sealed(tmp_path, pilot_items, "pilot")

    def change(published: dict[str, Any]) -> None:
        target = published
        *parents, leaf = field.split(".")
        for parent in parents:
            target = target[parent]
        target[leaf] = value

    problems = _tampered(tmp_path, "pilot", change, rehash=True)
    assert all(isinstance(p, str) for p in problems)
    # A pilot may leave the cut-off unset and bind no protocol; every other value is wrong.
    legitimate = (field, value) in [("bindings.cutoff", None), ("bindings.protocol", [])]
    assert bool(problems) is not legitimate, problems


@pytest.mark.parametrize("cutoff", ["someday", "2026-13-01", "张三", ""])
def test_cli_refuses_a_cutoff_that_is_not_a_date(
    tmp_path: Path, pilot_items: list[BenchmarkItem], cutoff: str
) -> None:
    files = _formal_inputs(tmp_path, pilot_items)
    argv = ["seal", "--tier", "pilot", "--cutoff", cutoff]
    for flag in ("items", "authors", "exposed-documents", "exposed-questions"):
        argv += [f"--{flag}", str(files[flag])]
    for flag, path in _outputs(tmp_path, "pilot").items():
        argv += [f"--{flag}", str(path)]
    with pytest.raises(SystemExit) as raised:
        ihs.main(argv)
    assert raised.value.code == 2
    assert not any(path.exists() for path in _outputs(tmp_path, "pilot").values())


# Round 6 P1-A: a repeated key cannot hide an invalid first value --------------------------


def _prepend(fields: str) -> Any:
    """Insert raw ``"key": value`` pairs right after the opening brace of a JSONL row."""

    def change(line: str) -> str:
        assert line.startswith("{")
        return "{" + fields + "," + line[1:]

    return change


DUPLICATE_CASES = [
    # Codex: invalid first value, then the row's own legal value under the same key
    *[("authors", _prepend(f'"author_id": {t}')) for t in ("1e309", "9007199254740992", "NaN")],
    *[
        ("exposed-questions", _prepend(f'"diagnostic": {t}, "diagnostic": 1'))
        for t in ("1e309", "9007199254740992", "-Infinity")
    ],
    *[
        ("items", _prepend(f'"legacy": {{"n": {t}}}, "legacy": {{}}'))
        for t in ("1e309", "9007199254740992", "NaN")
    ],
    # a repeated key is refused even when every value is legal, and at any depth
    ("authors", _prepend('"author_id": "author-y"')),
    ("authors", _prepend('"phone": "13800000000", "phone": "x"')),
    ("items", _prepend('"legacy": {"k": 1e309, "k": 1}')),
    ("items", _prepend('"legacy": {"a": [{"k": 1, "k": 2}]}')),
]


@pytest.mark.parametrize(("name", "change"), DUPLICATE_CASES)
def test_a_repeated_key_never_reaches_a_formal_seal(
    tmp_path: Path, sized100: tuple[dict[str, Any], list[BenchmarkItem]], name: str, change: Any
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    _rewrite_first(files[name], change)
    assert ihs.main(_check_final_argv(files, plan_path)) == 1
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 1
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".ihs-")]


def test_a_repeated_key_in_the_plan_file_is_refused(
    tmp_path: Path, sized100: tuple[dict[str, Any], list[BenchmarkItem]]
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    text = plan_path.read_text("utf-8")
    plan_path.write_text('{"total": 1e309, ' + text[1:], "utf-8")
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 1
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())


@pytest.mark.parametrize("target", ["out", "commitment", "salts"])
def test_verify_refuses_a_sealed_file_with_a_repeated_key(
    tmp_path: Path, sized100: tuple[dict[str, Any], list[BenchmarkItem]], target: str
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 0
    out = _outputs(tmp_path, "formal")
    digest = json.loads(out["commitment"].read_text("utf-8"))["commitment_sha256"]
    argv = [*_verify_argv(tmp_path, "formal"), "--expect-commitment-sha256", digest]
    assert ihs.main(argv) == 0
    first = {"out": '"legacy": {"n": 1e309}', "commitment": '"items": 1e309'}
    pair = first.get(target, '"x": 1, "x": 2')
    text = out[target].read_text("utf-8")
    out[target].write_text("{" + pair + "," + text.lstrip()[1:], "utf-8")
    assert ihs.main(argv) == 1


def test_strict_json_refuses_repeated_keys_without_naming_them() -> None:
    for text in ('{"a": 1, "a": 1}', '{"x": {"SYNTHETIC-NAME": 1, "SYNTHETIC-NAME": 2}}'):
        with pytest.raises(ValueError) as refused:
            ihs.load_strict_json(text)
        assert str(refused.value) == "duplicate key"
    assert ihs.load_strict_json('{"a": {"b": 1}, "c": [{"b": 2}]}') == {
        "a": {"b": 1},
        "c": [{"b": 2}],
    }


# Round 6 P1-B: the constructor runs verify on the items it commits ------------------------


def _item_mutations(parts: dict[str, Any], dev: BenchmarkItem) -> dict[str, list[Any]]:
    sealed = list(parts["sealed"])
    other = sealed[0].model_copy(update={"item_id": f"{PRIVATE}-unsalted"})
    return {
        "dev_first": [dev, *sealed[1:]],  # Codex
        "duplicate_id": [sealed[0], sealed[0], *sealed[2:]],  # Codex
        "duplicate_appended": [*sealed, sealed[0]],
        "unsalted_item": [*sealed[:-1], other],
        "dev_all": [item.model_copy(update={"split": dev.split}) for item in sealed],
    }


@pytest.mark.parametrize(
    "mutation",
    ["dev_first", "duplicate_id", "duplicate_appended", "unsalted_item", "dev_all"],
)
def test_the_api_constructor_refuses_items_verify_would_reject(
    formal_parts: dict[str, Any], formal_items: list[BenchmarkItem], mutation: str
) -> None:
    items = _item_mutations(formal_parts, formal_items[0])[mutation]
    with pytest.raises(ValueError) as refused:
        _build(formal_parts, items=items)
    assert PRIVATE not in str(refused.value)
    for item in items:
        assert item.item_id not in str(refused.value)


def test_whatever_the_constructor_returns_verifies(
    formal_parts: dict[str, Any], formal_items: list[BenchmarkItem]
) -> None:
    """Property over item lists: either the constructor refuses, or verify accepts."""

    sealed = list(formal_parts["sealed"])
    candidates = [
        sealed,
        list(reversed(sealed)),
        sealed[:-1],
        [*sealed[1:], sealed[0]],
        *_item_mutations(formal_parts, formal_items[0]).values(),
    ]
    for items in candidates:
        try:
            published = _build(formal_parts, items=items)
        except ValueError:
            continue
        assert ihs.verify(items, published, formal_parts["salts"]) == []


def test_a_commitment_whose_counts_disagree_with_its_entries_is_refused(
    formal_parts: dict[str, Any],
) -> None:
    published = _build(formal_parts)
    assert ihs.published_problems(published) == []
    variants = []
    fewer = json.loads(json.dumps(published))
    fewer["item_sha256"].pop(next(iter(fewer["item_sha256"])))
    variants.append(fewer)
    shifted = json.loads(json.dumps(published))
    name = next(iter(shifted["question_type"]))
    shifted["question_type"][name] += 1
    variants.append(shifted)
    behaviour = json.loads(json.dumps(published))
    name = next(iter(behaviour["expected_behavior"]))
    behaviour["expected_behavior"][name] -= 1
    variants.append(behaviour)
    for variant in variants:
        variant["commitment_sha256"] = ihs.commitment_sha256(variant)
        assert ihs.published_problems(variant), variant["items"]


# Round 6 P2: wrong count types and diagnostics ---------------------------------------------

COUNT_WRONG = [[], {}, "x", None]


@pytest.mark.parametrize("value", COUNT_WRONG, ids=[repr(v) for v in COUNT_WRONG])
@pytest.mark.parametrize("field", ["question_type.comparison", "expected_behavior.answer"])
def test_a_wrongly_typed_count_is_reported_not_raised(
    tmp_path: Path, formal_items: list[BenchmarkItem], field: str, value: Any
) -> None:
    _sealed(tmp_path, formal_items, "formal")

    def change(published: dict[str, Any]) -> None:
        dimension, name = field.split(".")
        published[dimension][name] = value

    problems = _tampered(tmp_path, "formal", change, rehash=True)
    assert problems and all(isinstance(p, str) for p in problems)


def test_a_wrongly_typed_count_fails_the_cli_without_a_traceback(
    tmp_path: Path,
    formal_items: list[BenchmarkItem],
    capsys: pytest.CaptureFixture[str],
) -> None:
    _sealed(tmp_path, formal_items, "formal")
    path = _outputs(tmp_path, "formal")["commitment"]
    published = json.loads(path.read_text("utf-8"))
    published["question_type"]["comparison"] = []
    published["commitment_sha256"] = ihs.commitment_sha256(published)
    path.write_text(json.dumps(published), "utf-8")
    assert ihs.main(_verify_argv(tmp_path, "formal")) == 1
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "legacy",
    [
        '{"SYNTHETIC-KEY-张三": 1e309}',
        '{"ok": [{"SYNTHETIC-KEY-张三": NaN}]}',
        '{"SYNTHETIC-KEY-张三": 1, "SYNTHETIC-KEY-张三": 2}',
    ],
)
def test_diagnostics_never_echo_an_undeclared_input_key(
    tmp_path: Path,
    sized100: tuple[dict[str, Any], list[BenchmarkItem]],
    capsys: pytest.CaptureFixture[str],
    legacy: str,
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    _rewrite_first(files["items"], _replace_value("legacy", legacy))
    capsys.readouterr()
    assert ihs.main(_check_final_argv(files, plan_path)) == 1
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 1
    captured = capsys.readouterr()
    assert "SYNTHETIC-KEY" not in captured.out + captured.err
    assert "张三" not in captured.out + captured.err
    report = ihs.Report()
    list(ihs.read_jsonl(files["items"], report, "schema"))
    assert report.errors and "SYNTHETIC-KEY" not in json.dumps(report.errors)


def test_diagnostics_still_name_declared_fields() -> None:
    assert ihs.json_problem({"legacy": {"n": float("inf")}}) == "$.legacy.<key>: non-finite number"
    assert ihs.json_problem({"evidence_spans": [{"start": 10**20}]}) == (
        "$.evidence_spans[0].start: integer out of range"
    )


def test_the_constructor_never_echoes_item_ids(formal_parts: dict[str, Any]) -> None:
    sealed = list(formal_parts["sealed"])
    named = sealed[0].model_copy(
        update={"item_id": f"{PRIVATE}-张三", "legacy": {"n": float("nan")}}
    )
    salts = {**formal_parts["salts"], named.item_id: "0" * 32}
    for items in ([named, *sealed[1:]], [*sealed[1:], named, named]):
        with pytest.raises(ValueError) as refused:
            ihs.commitment(
                items,
                salts,
                tier="formal",
                bindings=formal_parts["bindings"],
                plan=ihs.DEFAULT_PLAN,
            )
        assert PRIVATE not in str(refused.value) and "张三" not in str(refused.value)


# Round 6 (Codex 7869010567) P1: Python values that are not JSON ---------------------------

NOT_JSON = [
    {float("inf")},
    frozenset({"x"}),
    Decimal("NaN"),
    Decimal("1.5"),
    b"hello",
    (1, 2),
    ("x",),
    object(),
]


@pytest.mark.parametrize("value", NOT_JSON, ids=[type(v).__name__ for v in NOT_JSON])
def test_python_values_that_are_not_json_are_refused_everywhere(
    formal_parts: dict[str, Any], value: Any
) -> None:
    sealed = list(formal_parts["sealed"])
    sealed[0] = sealed[0].model_copy(update={"legacy": {"a": [value]}})
    assert ihs.item_contract_problems([sealed[0]])
    assert "json" in _checks(_check([sealed[0]]))
    with pytest.raises(ValueError):
        ihs.seal([sealed[0]])
    with pytest.raises(ValueError):
        _build(formal_parts, items=sealed)
    published = _build(formal_parts)
    assert ihs.verify(sealed, published, formal_parts["salts"])


def test_plain_json_legacy_values_and_schema_types_are_accepted(
    formal_parts: dict[str, Any],
) -> None:
    sealed = list(formal_parts["sealed"])
    legacy = {"a": [1, "x", None, True, 2.5, {"b": [-3, []]}], "c": {}}
    assert ihs.item_contract_problems(sealed) == []  # enums, datetimes of the schema
    assert ihs.item_contract_problems([sealed[0].model_copy(update={"legacy": legacy})]) == []


# Round 6 (Codex 7869010567) P1: no private identifier in any output ----------------------


def _all_output(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    return captured.out + captured.err


IDENTITY_CASES = [
    ("authors", _replace_value("author_id", "true")),  # Codex
    ("authors", _prepend('"SYNTH-张三-13800000000": 1e309')),  # Codex: key as identity
    ("authors", _prepend('"SYNTH-张三-13800000000": "x"')),
    ("exposed-questions", _prepend('"SYNTH-张三-13800000000": 1e309')),
    ("items", _prepend('"SYNTH-张三-13800000000": 1')),
    ("items", _replace_value("legacy", '{"SYNTH-张三-13800000000": NaN}')),
    *INPUT_CASES,
    *DUPLICATE_CASES,
]


@pytest.mark.parametrize(("name", "change"), IDENTITY_CASES)
def test_check_and_seal_output_names_no_private_identifier(
    tmp_path: Path,
    sized100: tuple[dict[str, Any], list[BenchmarkItem]],
    capsys: pytest.CaptureFixture[str],
    name: str,
    change: Any,
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    _rewrite_first(files[name], change)
    capsys.readouterr()
    assert ihs.main(_check_final_argv(files, plan_path)) == 1
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 1
    output = _all_output(capsys)
    for secret in (PRIVATE, "author-x", "张三", "13800000000", "SYNTH"):
        assert secret not in output, (secret, output[:400])
    assert not any(path.exists() for path in _outputs(tmp_path, "formal").values())


def test_redacted_output_still_locates_the_item(
    tmp_path: Path,
    sized100: tuple[dict[str, Any], list[BenchmarkItem]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    _rewrite_first(files["authors"], _replace_value("author_id", "true"))
    capsys.readouterr()
    assert ihs.main(_check_final_argv(files, plan_path)) == 1
    report = json.loads(capsys.readouterr().out)
    messages = " ".join(entry["message"] for entry in report["errors"])
    assert "authors.jsonl:1" in messages and "item@items.jsonl:1" in messages


def test_verify_output_names_no_private_identifier(
    tmp_path: Path,
    sized100: tuple[dict[str, Any], list[BenchmarkItem]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    plan, items = sized100
    files = _formal_inputs(tmp_path, items)
    plan_path = _write_plan(tmp_path, plan)
    assert _cli_seal(tmp_path, files, "formal", plan_path) == 0
    out = _outputs(tmp_path, "formal")
    lines = out["out"].read_text("utf-8").splitlines()
    edited = json.loads(lines[1])
    edited["question"] += "（改）"
    out["out"].write_text("\n".join([lines[0], lines[0], json.dumps(edited), *lines[3:]]) + "\n")
    capsys.readouterr()
    argv = [*_verify_argv(tmp_path, "formal"), "--authors", str(files["authors"])]
    assert ihs.main(argv) == 1
    output = _all_output(capsys)
    assert PRIVATE not in output and "author-x" not in output
    assert "item@" in output


@pytest.mark.parametrize(
    "changes",
    [
        {"bindings": {"SYNTH-张三-13800000000": "x"}},
        {"plan": {**ihs.DEFAULT_PLAN, "SYNTH-张三-13800000000": 1}},
    ],
)
def test_constructor_errors_never_echo_an_undeclared_name(
    formal_parts: dict[str, Any], changes: dict[str, Any]
) -> None:
    with pytest.raises(ValueError) as refused:
        _build(formal_parts, **dict(changes))
    assert "SYNTH" not in str(refused.value) and "张三" not in str(refused.value)


def test_verify_never_echoes_an_undeclared_commitment_name(
    tmp_path: Path, pilot_items: list[BenchmarkItem]
) -> None:
    _sealed(tmp_path, pilot_items, "pilot")

    def change(published: dict[str, Any]) -> None:
        published["SYNTH-张三"] = 1
        published["bindings"]["SYNTH-李四"] = 1
        published["schema"] = "SYNTH-王五"

    for rehash in (True, False):
        problems = _tampered(tmp_path, "pilot", change, rehash=rehash)
        assert problems and "SYNTH" not in " ".join(problems)


def test_the_redactor_matches_whole_identifiers_only() -> None:
    redact = ihs.Redactor()
    redact.item("ihs-1", "item@a:1")
    redact.item("ihs-10", "item@a:10")
    redact.person("张三")
    assert redact("ihs-10 and ihs-1; ihs-100 stays") == "item@a:10 and item@a:1; ihs-100 stays"
    assert redact({"x": ["by 张三"]}) == {"x": ["by person#1"]}


# Round 7 (Codex 7869460258): the full nested schema, declared types only, no ids ----------


class _Colour(Enum):
    RED = "red"


def _patched(parts: dict[str, Any], patch: dict[str, Any]) -> list[BenchmarkItem]:
    sealed = list(parts["sealed"])
    index = next(i for i, item in enumerate(sealed) if item.annotations)
    row = sealed[index]
    note = row.annotations[0].model_copy(update=patch)
    sealed[index] = row.model_copy(update={"annotations": [note, *row.annotations[1:]]})
    return sealed


NESTED_PATCHES = [
    {"annotator_id": 123},  # Codex
    {"annotator_id": False},  # Codex
    {"verdict": "INVALID"},  # Codex
    {"annotator_id": ""},
    {"annotated_at": "yesterday"},
]


@pytest.mark.parametrize("patch", NESTED_PATCHES, ids=[str(p) for p in NESTED_PATCHES])
def test_a_nested_schema_violation_is_refused_by_api_and_file_alike(
    tmp_path: Path, formal_parts: dict[str, Any], patch: dict[str, Any]
) -> None:
    items = _patched(formal_parts, patch)
    bad = next(item for item in items if item not in formal_parts["sealed"])
    assert ihs.item_contract_problems([bad])
    with pytest.raises(ValueError):
        ihs.seal([bad])
    with pytest.raises(ValueError):
        _build(formal_parts, items=items)
    assert ihs.verify(items, _build(formal_parts), formal_parts["salts"])
    # the same item through a file is refused at reading, and nothing is written
    path = tmp_path / "items.jsonl"
    path.write_text(
        "\n".join(item.model_dump_json(warnings=False) for item in items) + "\n", "utf-8"
    )
    report = ihs.Report()
    assert len(ihs.read_items(path, report)) == len(items) - 1 and report.errors


@pytest.mark.parametrize(
    "value",
    [date(2026, 1, 1), datetime(2026, 1, 1, 8, 0), _Colour.RED, Split.TEST],
    ids=["date", "datetime", "custom_enum", "schema_enum"],
)
def test_declared_types_are_accepted_only_where_the_schema_declares_them(
    formal_parts: dict[str, Any], value: Any
) -> None:
    sealed = list(formal_parts["sealed"])
    bad = sealed[0].model_copy(update={"legacy": {"a": [value]}})
    assert ihs.item_contract_problems([bad])
    with pytest.raises(ValueError):
        ihs.seal([bad])
    with pytest.raises(ValueError):
        _build(formal_parts, items=[bad, *sealed[1:]])
    assert ihs.item_contract_problems(sealed) == []


ITEM_FIELD_WRONG = [123, None, True, [], {}, "x", float("nan")]


@pytest.mark.parametrize("value", ITEM_FIELD_WRONG, ids=[repr(v) for v in ITEM_FIELD_WRONG])
@pytest.mark.parametrize(
    "name",
    [
        "item_id",
        "question",
        "split",
        "status",
        "provenance",
        "evidence_spans",
        "annotations",
        "expected_answer_points",
        "question_type",
        "published_on",
        "should_refuse",
    ],
)
def test_wrongly_typed_item_fields_are_refused_without_a_traceback(
    formal_parts: dict[str, Any], name: str, value: Any
) -> None:
    """Fuzz over item fields set through ``model_copy`` (no validation): every API entry
    either refuses with ValueError or reports problems; none raises anything else."""

    sealed = list(formal_parts["sealed"])
    bad = sealed[0].model_copy(update={name: value})
    items = [bad, *sealed[1:]]
    report = ihs.Report()
    ihs.check_items(
        items,
        report,
        authors={},
        exposed_documents=set(),
        exposed_questions=[],
        cutoff=None,
        near_duplicate=0.6,
        plan=None,
    )
    assert all(isinstance(e["message"], str) for e in report.errors)
    found = ihs.verify(items, _build(formal_parts), formal_parts["salts"])
    if ihs.item_contract_problems([bad]):
        assert "json" in _checks(report)
        with pytest.raises(ValueError):
            ihs.seal([bad])
        with pytest.raises(ValueError):
            _build(formal_parts, items=items)
        assert found
    else:  # a legal value: a different item, which the commitment does not hold
        assert getattr(bad, name) != getattr(sealed[0], name)
        assert found
    assert all(isinstance(p, str) for p in found)


def test_python_api_outputs_carry_no_private_id(
    formal_parts: dict[str, Any], sized100: tuple[dict[str, Any], list[BenchmarkItem]]
) -> None:
    _, items = sized100
    named = items[0].model_copy(update={"legacy": {"x": [float("nan")]}})
    # seal: the exception names a position
    with pytest.raises(ValueError) as refused:
        ihs.seal([named, *items[1:]])
    assert PRIVATE not in str(refused.value) and "item[0]" in str(refused.value)
    # item_contract_problems: a position
    assert all(PRIVATE not in p for p in ihs.item_contract_problems([named]))
    # verify with another round's well-formed salts
    sealed, _ = ihs.seal(items)
    _, other = ihs.seal(items)
    problems = ihs.verify(sealed, _build(formal_parts), other)
    assert problems and not any(PRIVATE in p for p in problems)
    # check_items: report entries name positions and person numbers
    report = ihs.Report()
    ihs.check_items(
        items,
        report,
        authors={},
        exposed_documents=set(),
        exposed_questions=[("dev.jsonl", "完全不同的开发问题", "freeform")],
        cutoff=None,
        near_duplicate=0.6,
        plan=None,
        mode="final",
    )
    text = json.dumps(report.as_dict(), ensure_ascii=False)
    assert report.errors and PRIVATE not in text and "item[" in text


# Round 8 (Codex 7874382946): the object read is the object written ---------------------


def _first(parts: dict[str, Any], field_name: str) -> int:
    return next(
        i for i, item in enumerate(parts["sealed"]) if getattr(item, field_name) is not None
    )


def _coerced_item(parts: dict[str, Any], name: str, make: Any) -> list[BenchmarkItem]:
    sealed = list(parts["sealed"])
    index = _first(parts, name)
    sealed[index] = sealed[index].model_copy(update={name: make(getattr(sealed[index], name))})
    return sealed


def _coerced_note(parts: dict[str, Any], make: Any) -> list[BenchmarkItem]:
    sealed = list(parts["sealed"])
    index = next(i for i, item in enumerate(sealed) if item.annotations)
    row = sealed[index]
    sealed[index] = row.model_copy(
        update={"annotations": [make(row.annotations[0]), *row.annotations[1:]]}
    )
    return sealed


def _note_field(name: str, make: Any) -> Any:
    return lambda note: note.model_copy(update={name: make(getattr(note, name))})


# Values that validation would quietly coerce into the declared type.
COERCED = {
    "should_refuse_str": lambda p: _coerced_item(p, "should_refuse", lambda v: str(v).lower()),
    "should_refuse_int": lambda p: _coerced_item(p, "should_refuse", int),
    "question_type_value": lambda p: _coerced_item(p, "question_type", lambda v: v.value),
    "split_value": lambda p: _coerced_item(p, "split", lambda v: v.value),
    "provenance_value": lambda p: _coerced_item(p, "provenance", lambda v: v.value),
    "status_value": lambda p: _coerced_item(p, "status", lambda v: v.value),
    "behavior_value": lambda p: _coerced_item(p, "expected_behavior", lambda v: v.value),
    "phenomena_value": lambda p: _coerced_item(
        p, "phenomena", lambda v: [x.value for x in v] or ["multi_hop"]
    ),
    "note_as_dict": lambda p: _coerced_note(p, lambda note: note.model_dump()),
    "note_refuse_int": lambda p: _coerced_note(p, _note_field("should_refuse", int)),
    "note_time_str": lambda p: _coerced_note(
        p, _note_field("annotated_at", lambda v: (v or datetime(2026, 8, 1)).isoformat())
    ),
}


@pytest.mark.parametrize("name", sorted(COERCED))
def test_a_value_validation_would_coerce_is_refused_before_any_formal_flag(
    tmp_path: Path, formal_parts: dict[str, Any], name: str
) -> None:
    items = COERCED[name](formal_parts)
    # identity: a StrEnum compares equal to its .value, so == would not find it
    bad = next(a for a, b in zip(items, formal_parts["sealed"], strict=True) if a is not b)
    found = ihs.item_contract_problems([bad])
    assert found and "not of the type the schema declares" in found[0]
    assert PRIVATE not in " ".join(found)
    with pytest.raises(ValueError):
        ihs.seal([bad])
    with pytest.raises(ValueError):
        _build(formal_parts, items=items)
    report = ihs.Report()
    ihs.check_items(
        items,
        report,
        authors={},
        exposed_documents=set(),
        exposed_questions=[],
        cutoff=None,
        near_duplicate=0.6,
        plan=None,
    )
    assert "json" in _checks(report)
    published = _build(formal_parts)
    assert ihs.verify(items, published, formal_parts["salts"])
    # Read back, the coerced value is the original one again: the file verifies. Only the
    # schema's writer warns here; every tool entry above is silent (run with -W error).
    path = tmp_path / "items.jsonl"
    with pytest.warns(UserWarning, match="serializer"):
        path.write_text(ihs.items_to_jsonl(items), encoding="utf-8")
    loaded = ihs.read_items(path, ihs.Report())
    assert ihs.verify(loaded, published, formal_parts["salts"]) == []


def test_whatever_the_api_accepts_verifies_again_after_a_file_round_trip(
    tmp_path: Path, formal_parts: dict[str, Any]
) -> None:
    """The property behind Round 8: a commitment the API grants must hold for the file
    the project's own writer produces from the same items."""

    published = _build(formal_parts)
    assert published["formal_acceptance"] is True
    path = tmp_path / "items.jsonl"
    path.write_text(ihs.items_to_jsonl(formal_parts["sealed"]), encoding="utf-8")
    report = ihs.Report()
    loaded = ihs.read_items(path, report)
    assert not report.errors and len(loaded) == len(formal_parts["sealed"])
    assert ihs.verify(loaded, published, formal_parts["salts"]) == []


@pytest.mark.parametrize("value", ITEM_FIELD_WRONG, ids=[repr(v) for v in ITEM_FIELD_WRONG])
@pytest.mark.parametrize(
    "name", ["should_refuse", "question_type", "split", "status", "annotations"]
)
def test_an_item_the_api_accepts_survives_the_file_round_trip(
    tmp_path: Path, formal_parts: dict[str, Any], name: str, value: Any
) -> None:
    sealed = list(formal_parts["sealed"])
    bad = sealed[0].model_copy(update={name: value})
    if ihs.item_contract_problems([bad]):
        return
    path = tmp_path / "one.jsonl"
    path.write_text(ihs.items_to_jsonl([bad]), encoding="utf-8")
    report = ihs.Report()
    (loaded,) = ihs.read_items(path, report)
    assert not report.errors
    salts = {bad.item_id: formal_parts["salts"][bad.item_id]}
    assert ihs.item_digest(loaded, salts[bad.item_id]) == ihs.item_digest(bad, salts[bad.item_id])


# Round 9 (Codex 7875263778): a sealed file verifies as written -------------------------

# U+2028, U+2029 and U+0085 stay raw in a JSON string written with ensure_ascii=False;
# str.splitlines breaks there. LF and CR are always escaped; U+3000 is not a line break.
LINE_LIKE = ["\u2028", "\u2029", "\x85", "\n", "\r", "\u3000", "\x0b\x0c\x1c\x1d\x1e"]


def _flags(files: dict[str, Path]) -> list[str]:
    return [x for name, path in files.items() for x in (f"--{name}", str(path))]


@pytest.mark.parametrize("char", LINE_LIKE, ids=[f"U+{ord(c[0]):04X}" for c in LINE_LIKE])
def test_a_formal_cli_seal_verifies_its_own_files_whatever_the_text_holds(
    tmp_path: Path, char: str
) -> None:
    """Codex's reproduction: one escaped line separator in an optional note made the
    sealed file read as 101 lines, 99 items."""

    plan = _sized_plan(100)
    items = _plan_set(plan, prefix="SYNTHETIC9", seed=60019)
    files = _formal_inputs(tmp_path, items)
    files["plan"] = _write_plan(tmp_path, plan)
    out = _outputs(tmp_path, "formal")
    lines = files["items"].read_bytes().split(b"\n")
    row = json.loads(lines[0])
    row["notes"] = f"A{char}B"
    lines[0] = json.dumps(row, ensure_ascii=True).encode()
    files["items"].write_bytes(b"\n".join(lines))
    common = ["--cutoff", "2026-09-01", *_flags(files)]
    assert ihs.main(["check", "--final", *common]) == 0
    assert ihs.main(["seal", "--tier", "formal", *common, *_flags(out)]) == 0
    published = json.loads(out["commitment"].read_text(encoding="utf-8"))
    assert published["formal_acceptance"] is True and published["items"] == 100
    verify = [
        *_verify_argv(tmp_path, "formal"),
        *_flags({k: v for k, v in files.items() if k != "items"}),
        "--expect-commitment-sha256",
        published["commitment_sha256"],
    ]
    assert ihs.main(verify) == 0
    # the written file holds the character raw where JSON allows it, and still reads whole
    report = ihs.Report()
    assert len(ihs.read_items(out["out"], report)) == 100 and not report.errors


def test_line_boundaries_are_lf_only() -> None:
    assert ihs.text_lines("a\u2028b\nc\u2029d\x85e\r\nf\n") == ["a\u2028b", "c\u2029d\x85e", "f"]
    assert ihs.text_lines("") == [] and ihs.text_lines("x") == ["x"]
    assert ihs.text_lines("x\n\n") == ["x", ""]


def test_redaction_labels_use_the_same_line_numbers_as_reading(tmp_path: Path) -> None:
    items = _plan_set(_sized_plan(100), prefix=PRIVATE, seed=60021)[:3]
    text = ihs.items_to_jsonl(items)
    first, rest = text.split("\n", 1)
    row = json.loads(first)
    row["notes"] = "甲\u2028乙\u2029丙\x85丁"
    path = tmp_path / "items.jsonl"
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n" + rest, encoding="utf-8")
    lines: dict[str, str] = {}
    report = ihs.Report()
    loaded = ihs.read_items(path, report, lines)
    assert len(loaded) == 3 and not report.errors
    assert [lines[item.item_id] for item in loaded] == [f"item@items.jsonl:{n}" for n in (1, 2, 3)]
    redact = ihs.redactor_for(path)
    assert redact(f"{items[2].item_id} differs") == "item@items.jsonl:3 differs"


# Round 10 (Codex 7876108971): plain-text isolation lists keep every exposure -------------

# Path.read_text turns a lone CR into LF (universal newlines), so CR is a control here.
OTHER_BREAKS = ["\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e"]
LIST_KEYS = {
    "exposed-documents": ("document_isolation", lambda row: row.source_document_ids[0]),
    "exposed-families": ("family_isolation", lambda row: row.document_family),
}


def _list_case(tmp_path: Path, key: str, text: Any) -> tuple[dict[str, Path], dict[str, Path]]:
    plan = _sized_plan(100)
    rows = _plan_set(plan, prefix="DOC10", seed=60025)
    rows = [row.model_copy(update={"item_id": f"SYNTHETIC10-{i}"}) for i, row in enumerate(rows)]
    files = _formal_inputs(tmp_path, rows)
    files["plan"] = _write_plan(tmp_path, plan)
    known = LIST_KEYS[key][1](rows[0])
    assert known
    files[key].write_bytes(text(known).encode("utf-8"))
    return files, _outputs(tmp_path / "out", "formal")


def _check_and_seal(
    files: dict[str, Path], out: dict[str, Path], capsys: pytest.CaptureFixture[str]
) -> tuple[int, int, str]:
    out["out"].parent.mkdir(exist_ok=True)
    common = ["--cutoff", "2026-09-01", *_flags(files)]
    capsys.readouterr()
    checked = ihs.main(["check", "--final", *common])
    sealed = ihs.main(["seal", "--tier", "formal", *common, *_flags(out)])
    captured = capsys.readouterr()
    return checked, sealed, captured.out + captured.err


@pytest.mark.parametrize("char", OTHER_BREAKS, ids=[f"U+{ord(c):04X}" for c in OTHER_BREAKS])
@pytest.mark.parametrize("key", sorted(LIST_KEYS))
def test_an_exposed_identifier_after_another_line_break_still_blocks_sealing(
    tmp_path: Path, key: str, char: str, capsys: pytest.CaptureFixture[str]
) -> None:
    check, _ = LIST_KEYS[key]
    files, out = _list_case(tmp_path, key, lambda known: f"previous{char}{known}\n")
    checked, sealed, text = _check_and_seal(files, out, capsys)
    assert checked == 1 and sealed != 0
    assert not any(path.exists() for path in out.values())
    # the exposure itself is still found, and the ambiguous file is reported as such
    assert ihs.read_lines(files[key]) >= {"previous"} and check in text
    assert "line break(s) other than LF" in text


@pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"], ids=["LF", "CRLF", "CR"])
@pytest.mark.parametrize("key", sorted(LIST_KEYS))
def test_an_exposed_identifier_on_its_own_line_blocks_sealing(
    tmp_path: Path, key: str, ending: str, capsys: pytest.CaptureFixture[str]
) -> None:
    check, _ = LIST_KEYS[key]
    files, out = _list_case(tmp_path, key, lambda known: f"previous{ending}{known}{ending}")
    checked, sealed, text = _check_and_seal(files, out, capsys)
    assert checked == 1 and sealed != 0 and check in text
    assert "line break(s) other than LF" not in text
    assert not any(path.exists() for path in out.values())


@pytest.mark.parametrize("char", OTHER_BREAKS[:3], ids=["U+2028", "U+2029", "U+0085"])
def test_an_ambiguous_list_fails_closed_even_without_an_exposure(
    tmp_path: Path, char: str, capsys: pytest.CaptureFixture[str]
) -> None:
    files, out = _list_case(tmp_path, "exposed-documents", lambda _: f"a{char}b\nc\n")
    checked, sealed, text = _check_and_seal(files, out, capsys)
    assert checked == 1 and sealed != 0 and "line break(s) other than LF" in text
    assert not any(path.exists() for path in out.values())
