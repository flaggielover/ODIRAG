"""Round 6 (PR #6): adjudication-record integrity is one invariant for every
item and every entry point.

Two kinds of rule are kept apart:

A. record integrity (``annotation_integrity_errors``): one judgement per
   annotator, an adjudication needs annotations to settle, the adjudicator is
   independent, and a unanimous verdict is never overturned. Every split and
   status.
B. promotion (``promotion_errors``): only when an item claims ``accepted`` or
   ``test``.

The matrix below runs the same records through the constructor, direct JSON
loading, the CLI ``check``, ``apply_adjudications`` and the CLI
``apply-adjudications``, and requires the same integrity verdict from all of
them. Synthetic items only.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from itertools import product
from pathlib import Path
from typing import Any

import pytest

from app.benchmark.annotation import (
    PACKET_SCHEMA,
    AnnotationError,
    adjudication_packet,
    apply_adjudications,
    merge_annotations,
)
from app.benchmark.schema import (
    Adjudication,
    Annotation,
    BenchmarkItem,
    ItemStatus,
    Split,
    annotation_integrity_errors,
    item_rule_errors,
    items_to_jsonl,
    load_items,
    promotion_errors,
    sha256_text,
)

REPO = Path(__file__).resolve().parents[3]

# Phrases of the integrity rules (A). Promotion errors (B) are never mapped here.
INTEGRITY = {
    "duplicate": "an annotator judged the item more than once",
    "orphan": "an adjudication needs the annotations it settles",
    "dependent": "the adjudicator must not be one of the item's annotators",
    "overturn": "an adjudication cannot overturn a unanimous verdict",
}


@pytest.fixture(scope="module")
def cli() -> Any:
    script = REPO / "scripts/eval/benchmark_v2.py"
    spec = importlib.util.spec_from_file_location("benchmark_v2_cli_r6", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _ann(name: str, verdict: str, points: list[str] | None = None, chunk: str = "c-1") -> dict:
    return {
        "annotator_id": name,
        "verdict": verdict,
        "should_refuse": False,
        "evidence_chunk_ids": [chunk],
        "answer_points": points or ["二十万元"],
    }


def _item(split: str, status: str, annotations: list[dict], adjudication: dict | None) -> dict:
    payload: dict[str, Any] = {
        "item_id": "x",
        "question": "补贴最高多少",
        "split": split,
        "provenance": "human_authored",
        "status": status,
        "should_refuse": False,
        "expected_answer_points": ["二十万元"],
        "evidence_chunk_ids": ["c-1"],
        "source_document_ids": ["d-1"],
        "phenomena": ["explicit_fact"],
        "annotations": annotations,
    }
    if adjudication is not None:
        payload["adjudication"] = adjudication
    return payload


def _kinds(message: str) -> set[str]:
    return {kind for kind, phrase in INTEGRITY.items() if phrase in message}


def _outcome(call: Any) -> tuple[bool, set[str]]:
    """(accepted, integrity kinds named by the refusal)."""

    try:
        call()
    except (ValueError, AnnotationError) as exc:
        return False, _kinds(str(exc))
    return True, set()


# Split/status combinations an item may legitimately carry (test must be accepted).
PLACEMENTS = [
    (split.value, status.value)
    for split, status in product(Split, ItemStatus)
    if split is not Split.TEST or status is ItemStatus.ACCEPTED
]
PAIRS = {
    "REJECT+REJECT": ("REJECT", "REJECT"),
    "PASS+PASS": ("PASS", "PASS"),
    "FIX+FIX": ("FIX", "FIX"),
    "PASS+REJECT": ("PASS", "REJECT"),
}
OTHER_FIELDS = {
    "agree": {},
    "answer_points": {"points": ["十万元"]},
    "evidence": {"chunk": "c-2"},
}
ADJUDICATIONS = ["none", "legal", "overturn", "dependent"]


def _case(pair: str, other: str, adjudication: str) -> tuple[list[dict], dict | None, set[str]]:
    first, second = PAIRS[pair]
    annotations = [_ann("a1", first), _ann("a2", second, **OTHER_FIELDS[other])]
    unanimous = first if first == second else None
    expected: set[str] = set()
    if adjudication == "none":
        return annotations, None, expected
    if adjudication == "legal":
        verdict = unanimous or "PASS"
        adjudicator = "lead"
    elif adjudication == "overturn":
        # The only illegal verdict is one that rewrites a unanimous verdict;
        # on a real split any verdict may be decided.
        verdict = {"REJECT": "PASS", "PASS": "REJECT", "FIX": "PASS"}.get(unanimous or "", "PASS")
        adjudicator = "lead"
        if unanimous is not None:
            expected.add("overturn")
    else:
        verdict = unanimous or "PASS"
        adjudicator = "a1"
        expected.add("dependent")
    record = {
        "adjudicator_id": adjudicator,
        "verdict": verdict,
        "rationale": "c-1 states the cap",
        "answer_points": ["二十万元"],
        "evidence_chunk_ids": ["c-1"],
    }
    return annotations, record, expected


@pytest.mark.parametrize("adjudication", ADJUDICATIONS)
@pytest.mark.parametrize("other", list(OTHER_FIELDS))
@pytest.mark.parametrize("pair", list(PAIRS))
@pytest.mark.parametrize(("split", "status"), PLACEMENTS)
def test_every_entry_point_judges_the_records_alike(
    cli: Any, tmp_path: Path, split: str, status: str, pair: str, other: str, adjudication: str
) -> None:
    annotations, record, expected = _case(pair, other, adjudication)
    payload = _item(split, status, annotations, record)
    line = json.dumps(payload, ensure_ascii=False)
    items_file = tmp_path / "items.jsonl"
    items_file.write_text(line + "\n", encoding="utf-8")

    def check() -> None:
        cli.main(["check", "--items", str(items_file)])

    results = {
        "construct": _outcome(lambda: BenchmarkItem.model_validate(payload)),
        "json": _outcome(lambda: load_items(line)),
        "cli_check": _outcome(check),
    }
    # The integrity verdict is the same at every entry point ...
    for name, (_, kinds) in results.items():
        assert kinds == expected, (name, kinds, expected)
    # ... and is decided by the integrity rule, whatever the placement.
    direct = annotation_integrity_errors(
        [Annotation.model_validate(a) for a in annotations],
        None if record is None else Adjudication.model_validate(record),
    )
    assert {kind for error in direct for kind in _kinds(error)} == expected
    accepted = {ok for ok, _ in results.values()}
    assert len(accepted) == 1, results
    promoting = status == "accepted" or split == "test"
    if expected:
        assert accepted == {False}
    elif not promoting:
        # Without a promotion claim, coherent records are always accepted:
        # an incomplete or REJECTed candidate may be stored as it is.
        assert accepted == {True}, results

    if record is None:
        return
    # The annotation workflow, from the same item before adjudication.
    base_payload = _item("dev", "candidate", annotations, None)
    base = BenchmarkItem.model_validate(base_payload)
    packet = {
        "schema": "odirag-adjudication-packet-v1",
        "adjudicator_id": record["adjudicator_id"],
        "tasks": [
            {
                "item_id": "x",
                "decision": {k: v for k, v in record.items() if k != "adjudicator_id"},
            }
        ],
    }
    ok, kinds = _outcome(lambda: apply_adjudications([base], packet))
    assert kinds == expected and ok is (not expected), (ok, kinds)
    base_file = tmp_path / "base.jsonl"
    base_file.write_text(items_to_jsonl([base]), encoding="utf-8")
    packet_file = tmp_path / "packet.json"
    packet_file.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out.jsonl"
    ok, kinds = _outcome(
        lambda: cli.main(
            [
                "apply-adjudications",
                "--items",
                str(base_file),
                "--packet",
                str(packet_file),
                "--out",
                str(out),
            ]
        )
    )
    assert kinds == expected and ok is (not expected)
    assert out.exists() is ok
    if ok:
        # What the workflow writes is accepted by the readers again.
        assert load_items(out.read_text(encoding="utf-8"))[0].adjudication is not None


@pytest.mark.parametrize(("split", "status"), PLACEMENTS)
def test_duplicate_annotator_and_orphan_adjudication_are_refused_everywhere(
    split: str, status: str
) -> None:
    duplicate = _item(split, status, [_ann("a1", "PASS"), _ann("a1", "PASS")], None)
    orphan = _item(
        split,
        status,
        [],
        {"adjudicator_id": "lead", "verdict": "PASS", "rationale": "nothing to settle"},
    )
    for payload, kind in ((duplicate, "duplicate"), (orphan, "orphan")):
        for call in (
            lambda p=payload: BenchmarkItem.model_validate(p),
            lambda p=payload: load_items(json.dumps(p, ensure_ascii=False)),
        ):
            ok, kinds = _outcome(call)
            assert not ok and kind in kinds


def test_the_annotation_merge_keeps_one_judgement_per_annotator() -> None:
    base = BenchmarkItem.model_validate(_item("dev", "candidate", [_ann("a1", "PASS")], None))
    packet = {
        "schema": PACKET_SCHEMA,
        "annotator_id": "a1",
        "tasks": [{"item_id": "x", "judgement": {"verdict": "PASS", "should_refuse": False}}],
    }
    with pytest.raises(AnnotationError, match="already annotated"):
        merge_annotations([base], [packet])


@pytest.mark.parametrize("split", ["train", "dev"])
def test_incomplete_and_rejected_candidates_may_be_stored(split: str) -> None:
    # Unannotated, half-annotated and unanimously REJECTed candidates are
    # legitimate records; they simply cannot be promoted.
    for records in ([], [_ann("a1", "PASS")], [_ann("a1", "REJECT"), _ann("a2", "REJECT")]):
        for status in ("candidate", "rejected"):
            item = BenchmarkItem.model_validate(_item(split, status, records, None))
            assert item_rule_errors(item) == []
    rejected = [_ann("a1", "REJECT"), _ann("a2", "REJECT", points=["十万元"])]
    kept = {"adjudicator_id": "lead", "verdict": "REJECT", "rationale": "wording"}
    stored = BenchmarkItem.model_validate(_item(split, "rejected", rejected, kept))
    assert promotion_errors(stored) == []
    with pytest.raises(ValueError, match="final verdict is REJECT"):
        BenchmarkItem.model_validate(_item(split, "accepted", rejected, kept))
    with pytest.raises(ValueError, match="cannot overturn"):
        BenchmarkItem.model_validate(
            _item(split, "rejected", rejected, {**kept, "verdict": "PASS"})
        )


def test_promotion_checks_stay_off_for_unpromoted_items() -> None:
    # A disputed, unadjudicated candidate is not forced to meet accepted rules.
    disputed = [_ann("a1", "PASS"), _ann("a2", "REJECT")]
    item = BenchmarkItem.model_validate(_item("dev", "candidate", disputed, None))
    assert promotion_errors(item) == []
    with pytest.raises(ValueError, match="requires adjudication"):
        BenchmarkItem.model_validate(_item("dev", "accepted", disputed, None))


def test_test_eligibility_uses_both_rule_sets() -> None:
    from app.benchmark.splits import _test_eligible

    good = BenchmarkItem.model_validate(
        _item("dev", "accepted", [_ann("a1", "PASS"), _ann("a2", "PASS")], None)
    )
    assert _test_eligible(good)
    # model_copy skips validation; eligibility must still see the integrity rule.
    forged = good.model_copy(
        update={
            "adjudication": BenchmarkItem.model_validate(
                _item(
                    "dev",
                    "candidate",
                    [_ann("a1", "PASS"), _ann("a2", "REJECT")],
                    {"adjudicator_id": "lead", "verdict": "REJECT", "rationale": "r"},
                )
            ).adjudication
        }
    )
    assert not _test_eligible(forged)


@pytest.mark.parametrize("folder", ["candidate_v1_1", "legacy_phase_j"])
def test_tracked_v2_data_still_loads_and_keeps_its_hash(folder: str) -> None:
    base = REPO / "data/evaluation/v2" / folder
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    path = base / manifest["items_file"]
    if not path.exists():
        # The data-governance PR (#10) withholds the text of this file from the public
        # tree; its committed withheld view keeps every id, label and annotation field,
        # is pinned by the withheld registry, and must load under the same rules.
        path = base / "items.withheld.jsonl"
        registry = json.loads((base / "withheld.json").read_text(encoding="utf-8"))
        (entry,) = [
            row
            for row in registry["artifacts"]
            if row["withheld_path"].endswith(f"{folder}/items.withheld.jsonl")
        ]
        text = path.read_text(encoding="utf-8")
        assert sha256_text(text) == entry["withheld_sha256"]
    else:
        text = path.read_text(encoding="utf-8")
        assert sha256_text(text) == manifest["items_sha256"]
    items = load_items(text)
    assert len(items) == manifest["item_count"]
    assert items_to_jsonl(items) == text


# Spellings of one id: trailing space, case, NBSP, full-width letters.
ID_VARIANTS = ["alice ", "Alice", " alice", "ａｌｉｃｅ", "ALICE"]


@pytest.mark.parametrize("variant", ID_VARIANTS)
def test_a_spelling_variant_of_an_id_is_the_same_person(
    cli: Any, tmp_path: Path, variant: str
) -> None:
    duplicate = _item("test", "accepted", [_ann("alice", "PASS"), _ann(variant, "PASS")], None)
    dependent = _item(
        "dev",
        "candidate",
        [_ann("alice", "PASS"), _ann("bob", "REJECT")],
        {"adjudicator_id": variant, "verdict": "PASS", "rationale": "r"},
    )
    for payload, kind in ((duplicate, "duplicate"), (dependent, "dependent")):
        line = json.dumps(payload, ensure_ascii=False)
        items_file = tmp_path / f"{kind}.jsonl"
        items_file.write_text(line + "\n", encoding="utf-8")
        for call in (
            lambda p=payload: BenchmarkItem.model_validate(p),
            lambda text=line: load_items(text),
            lambda f=items_file: cli.main(["check", "--items", str(f)]),
        ):
            ok, kinds = _outcome(call)
            assert not ok and kind in kinds, (variant, kind)
    # The workflow agrees: a second packet under a variant id, and an adjudicator
    # whose id is a variant of an annotator's, are both refused.
    base = BenchmarkItem.model_validate(_item("dev", "candidate", [_ann("alice", "PASS")], None))
    packet = {
        "schema": PACKET_SCHEMA,
        "annotator_id": variant,
        "tasks": [{"item_id": "x", "judgement": {"verdict": "PASS", "should_refuse": False}}],
    }
    with pytest.raises(AnnotationError, match="already annotated"):
        merge_annotations([base], [packet])
    disputed = BenchmarkItem.model_validate(
        _item("dev", "candidate", [_ann("alice", "PASS"), _ann("bob", "REJECT")], None)
    )
    with pytest.raises(AnnotationError, match="adjudicator also annotated"):
        adjudication_packet([disputed], variant)
    forged = {
        "schema": "odirag-adjudication-packet-v1",
        "adjudicator_id": variant,
        "tasks": [{"item_id": "x", "decision": {"verdict": "PASS", "rationale": "r"}}],
    }
    with pytest.raises(AnnotationError, match="adjudicator must not be one of the item"):
        apply_adjudications([disputed], forged)


def test_distinct_people_stay_distinct() -> None:
    item = BenchmarkItem.model_validate(
        _item("test", "accepted", [_ann("alice", "PASS"), _ann("alicia", "PASS")], None)
    )
    assert item_rule_errors(item) == []


def test_run_checks_reapplies_the_annotation_rules() -> None:
    from app.benchmark.checks import run_checks

    good = BenchmarkItem.model_validate(
        _item("dev", "candidate", [_ann("a1", "PASS"), _ann("a2", "PASS")], None)
    )
    assert not [e for e in run_checks([good]).errors if e["check"] == "annotation_rules"]
    # Attribute writes and model_construct skip the validator; run_checks does not.
    mutated = good.model_copy(deep=True)
    mutated.annotations.append(Annotation.model_validate(_ann("a1", "PASS")))
    mutated.adjudication = Adjudication(adjudicator_id="a1", verdict="REJECT", rationale="r")
    constructed = BenchmarkItem.model_construct(
        **{
            **good.model_dump(),
            "item_id": "y",
            "annotations": [
                Annotation.model_validate(_ann("a1", "PASS")),
                Annotation.model_validate(_ann("a1 ", "PASS")),
            ],
        }
    )
    report = run_checks([mutated, constructed])
    messages = [e["message"] for e in report.errors if e["check"] == "annotation_rules"]
    assert not report.as_dict()["passed"]
    joined = " ".join(messages)
    for kind in ("duplicate", "dependent", "overturn"):
        assert INTEGRITY[kind] in joined, kind
    assert any(e["item_id"] == "y" for e in report.errors if e["check"] == "annotation_rules")
