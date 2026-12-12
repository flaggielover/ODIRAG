"""Research-integrity regressions for Benchmark V2 (review round 2, PR #6).

B6-01: public accessibility, source verification and a redistribution basis
are separate statuses, each backed by a verification record; the release gate
names what is missing, and unreleased text is an external, hash-pinned input.

B6-03: temporal sides come from every source and evidence document's date in
the registry; missing, uncertain and cross-cutoff evidence is excluded, never
moved into train/dev; registry families and shared evidence link components.

B6-04: shortcut p-values come from exchangeable group permutations (or are
marked exploratory / not testable), intervals are cluster-aware, and policy
names are counted separately from book-title marks.

B6-02: one promotion rule for the schema, the annotation workflow and direct
JSON loading. Final labels must come from a valid double annotation or an
independent adjudication, and every label must equal what they decided.
B6-02-R: verdict agreement is checked on its own, so a dispute on another
field never lets an adjudication overturn a unanimous verdict.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.benchmark.annotation import (
    ADJUDICATION_SCHEMA,
    AnnotationError,
    adjudication_packet,
    apply_adjudications,
    apply_consensus,
)
from app.benchmark.checks import run_checks
from app.benchmark.corpus import (
    ContentScope,
    CorpusInputError,
    CorpusManifest,
    RedistributionStatus,
    SourceDocument,
    corpus_version,
    hydrate_spans,
    load_external_corpus,
    metadata_to_jsonl,
    redact_spans,
    register_document,
    release_blockers,
    sensitive_pattern_hits,
    texts_to_jsonl,
    verify_spans,
)
from app.benchmark.schema import (
    BenchmarkItem,
    EvidenceSpan,
    Split,
    items_to_jsonl,
    load_items,
    promotion_errors,
    sha256_text,
)
from app.benchmark.shortcut import (
    cluster_bootstrap_interval,
    core_title,
    cv_majority_accuracy,
    exchangeable_group_permutation,
    policy_name_mentions,
    shortcut_test,
    title_mentions,
)
from app.benchmark.splits import (
    TemporalSide,
    assign_temporal_splits,
    item_document_ids,
    leakage_groups,
    temporal_side,
)


def _ann(name: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "annotator_id": name,
        "verdict": "PASS",
        "should_refuse": False,
        "evidence_chunk_ids": ["c-1"],
        "answer_points": ["二十万元"],
    }
    payload.update(overrides)
    return payload


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "item_id": "x",
        "question": "补贴最高多少",
        "split": "test",
        "provenance": "human_authored",
        "status": "accepted",
        "should_refuse": False,
        "expected_answer_points": ["二十万元"],
        "evidence_chunk_ids": ["c-1"],
        "source_document_ids": ["d-1"],
        "phenomena": ["explicit_fact"],
        "annotations": [_ann("a1"), _ann("a2")],
    }
    payload.update(overrides)
    return payload


def _rejected(payload: dict[str, Any], match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        BenchmarkItem.model_validate(payload)
    # Direct loading of a JSONL line goes through the very same rule.
    with pytest.raises(ValueError, match=match):
        load_items(json.dumps(payload, ensure_ascii=False))


def test_valid_double_annotation_is_accepted_in_test() -> None:
    item = BenchmarkItem.model_validate(_payload())
    assert item.split is Split.TEST
    assert promotion_errors(item) == []


def test_two_reject_annotations_cannot_reach_accepted_or_test() -> None:
    _rejected(
        _payload(annotations=[_ann("a1", verdict="REJECT"), _ann("a2", verdict="REJECT")]),
        "final verdict is REJECT",
    )
    _rejected(
        _payload(
            split="dev",
            annotations=[_ann("a1", verdict="REJECT"), _ann("a2", verdict="REJECT")],
        ),
        "final verdict is REJECT",
    )


def test_single_or_duplicate_annotator_is_not_double_annotation() -> None:
    _rejected(_payload(annotations=[_ann("a1")]), "two independent annotators")
    _rejected(_payload(annotations=[_ann("a1"), _ann("a1")]), "more than once")


def test_adjudicator_must_not_be_an_original_annotator() -> None:
    adjudication = {"adjudicator_id": "a1", "verdict": "PASS", "rationale": "mine"}
    _rejected(
        _payload(annotations=[_ann("a1"), _ann("a2", verdict="FIX")], adjudication=adjudication),
        "adjudicator must not be one of the item's annotators",
    )


def test_adjudication_cannot_overturn_a_unanimous_verdict() -> None:
    adjudication = {"adjudicator_id": "lead", "verdict": "PASS", "rationale": "override"}
    _rejected(
        _payload(
            annotations=[_ann("a1", verdict="REJECT"), _ann("a2", verdict="REJECT")],
            adjudication=adjudication,
        ),
        "cannot overturn a unanimous verdict",
    )


# --------------------------------------------------------------------------- #
# B6-02-R: verdict agreement is judged on the verdict alone. A dispute on
# another field opens that field to adjudication, never a unanimous verdict.
# --------------------------------------------------------------------------- #
def _cli_module() -> Any:
    import importlib.util
    import sys

    script = Path(__file__).resolve().parents[3] / "scripts/eval/benchmark_v2.py"
    spec = importlib.util.spec_from_file_location("benchmark_v2_cli", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _cli_check(tmp_path: Path, payload: dict[str, Any]) -> None:
    items = tmp_path / "items.jsonl"
    items.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    _cli_module().main(["check", "--items", str(items)])


def test_unanimous_reject_is_not_reopened_by_an_answer_point_dispute(tmp_path: Path) -> None:
    # Both annotators REJECT; they only word the answer points differently.
    payload = _payload(
        annotations=[
            _ann("a1", verdict="REJECT"),
            _ann("a2", verdict="REJECT", answer_points=["十万元"]),
        ],
        adjudication={
            "adjudicator_id": "lead",
            "verdict": "PASS",
            "rationale": "picks the first wording",
            "answer_points": ["二十万元"],
        },
    )
    match = r"cannot overturn a unanimous verdict \(annotators: REJECT, adjudication: PASS\)"
    _rejected(payload, match)
    _rejected(_payload(**{**payload, "split": "dev"}), match)
    with pytest.raises(ValueError, match=match):
        _cli_check(tmp_path, payload)
    # Keeping the verdict settles the wording but the item stays REJECTed.
    kept = {**payload["adjudication"], "verdict": "REJECT"}
    _rejected({**payload, "adjudication": kept}, "final verdict is REJECT")


def test_unanimous_pass_is_not_rewritten_through_another_field(tmp_path: Path) -> None:
    annotations = [_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])]
    for verdict in ("FIX", "REJECT"):
        _rejected(
            _payload(
                annotations=annotations,
                adjudication={
                    "adjudicator_id": "lead",
                    "verdict": verdict,
                    "rationale": "r",
                    "evidence_chunk_ids": ["c-1"],
                },
            ),
            rf"cannot overturn a unanimous verdict \(annotators: PASS, adjudication: {verdict}\)",
        )
    # The legitimate use: settle the disputed field and keep the verdict.
    item = BenchmarkItem.model_validate(
        _payload(
            annotations=annotations,
            adjudication={
                "adjudicator_id": "lead",
                "verdict": "PASS",
                "rationale": "c-1 states the cap",
                "evidence_chunk_ids": ["c-1"],
            },
        )
    )
    assert promotion_errors(item) == []
    # The annotation workflow (and so the apply-adjudications CLI) refuses the
    # overturn before writing anything.
    candidate = BenchmarkItem.model_validate(
        _payload(split="dev", status="candidate", annotations=annotations)
    )
    packet = adjudication_packet([candidate], "lead")
    assert packet["tasks"][0]["unanimous_verdict"] == "PASS"
    packet["tasks"][0]["decision"].update(
        verdict="REJECT", rationale="r", evidence_chunk_ids=["c-1"]
    )
    with pytest.raises(AnnotationError, match="cannot overturn a unanimous verdict"):
        apply_adjudications([candidate], packet)
    items_file = tmp_path / "merged.jsonl"
    items_file.write_text(items_to_jsonl([candidate]), encoding="utf-8")
    packet_file = tmp_path / "adj.json"
    packet_file.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "final.jsonl"
    with pytest.raises(AnnotationError, match="cannot overturn a unanimous verdict"):
        _cli_module().main(
            [
                "apply-adjudications",
                "--items",
                str(items_file),
                "--packet",
                str(packet_file),
                "--out",
                str(out),
            ]
        )
    assert not out.exists()


def test_a_split_verdict_is_still_decided_by_independent_adjudication(tmp_path: Path) -> None:
    annotations = [_ann("a1"), _ann("a2", verdict="REJECT")]
    _rejected(_payload(annotations=annotations), r"requires adjudication \(verdict\)")
    passed = _payload(
        annotations=annotations,
        adjudication={"adjudicator_id": "lead", "verdict": "PASS", "rationale": "c-1 holds"},
    )
    assert promotion_errors(BenchmarkItem.model_validate(passed)) == []
    assert load_items(json.dumps(passed, ensure_ascii=False))[0].adjudication is not None
    _cli_check(tmp_path, passed)
    _rejected(
        {**passed, "adjudication": {**passed["adjudication"], "verdict": "REJECT"}},
        "final verdict is REJECT",
    )
    _rejected(
        {**passed, "adjudication": {**passed["adjudication"], "adjudicator_id": "a2"}},
        "adjudicator must not be one of the item's annotators",
    )
    # The workflow path reaches the same decision.
    candidate = BenchmarkItem.model_validate(
        _payload(split="dev", status="candidate", annotations=annotations)
    )
    packet = adjudication_packet([candidate], "lead")
    assert packet["tasks"][0]["unanimous_verdict"] is None
    packet["tasks"][0]["decision"].update(verdict="PASS", rationale="c-1 holds")
    (final,) = apply_adjudications([candidate], packet)
    promoted = BenchmarkItem.model_validate(
        final.model_dump(mode="json") | {"status": "accepted", "split": "test"}
    )
    assert promotion_errors(promoted) == []


@pytest.mark.parametrize(
    ("field", "left", "right"),
    [
        ("should_refuse", False, True),
        ("evidence_chunk_ids", ["c-1"], ["c-2"]),
        ("question_type", "fact_lookup", "temporal"),
        ("answer_points", ["二十万元"], ["十万元"]),
        (
            "evidence_spans",
            [{"document_id": "d-1", "start": 0, "end": 2, "quote": "补贴"}],
            [{"document_id": "d-1", "start": 4, "end": 6, "quote": "最高"}],
        ),
    ],
)
def test_any_label_disagreement_needs_adjudication(field: str, left: Any, right: Any) -> None:
    _rejected(
        _payload(annotations=[_ann("a1", **{field: left}), _ann("a2", **{field: right})]),
        rf"requires adjudication \(.*{field}",
    )


def test_adjudication_without_a_decided_value_does_not_settle_a_disputed_label() -> None:
    # The adjudicator chose a verdict but not the disputed evidence: the item's
    # evidence is then nobody's decision.
    _rejected(
        _payload(
            annotations=[_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])],
            adjudication={"adjudicator_id": "lead", "verdict": "PASS", "rationale": "r"},
        ),
        "does not decide the disputed evidence_chunk_ids",
    )
    settled = BenchmarkItem.model_validate(
        _payload(
            evidence_chunk_ids=["c-2"],
            annotations=[_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])],
            adjudication={
                "adjudicator_id": "lead",
                "verdict": "PASS",
                "rationale": "the second chunk states the cap",
                "evidence_chunk_ids": ["c-2"],
            },
        )
    )
    assert settled.evidence_chunk_ids == ["c-2"]


@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        (
            {"should_refuse": True, "expected_answer_points": [], "phenomena": ["unanswerable"]},
            "should_refuse",
        ),
        ({"evidence_chunk_ids": ["c-9"]}, "evidence_chunk_ids"),
        ({"expected_answer_points": ["十万元"]}, "answer_points"),
        ({"question_type": "temporal"}, "question_type"),
    ],
)
def test_item_labels_must_equal_the_annotators_decision(
    overrides: dict[str, Any], field: str
) -> None:
    # Both annotators agree; the item claims something neither of them said.
    annotations = [_ann("a1", question_type="fact_lookup"), _ann("a2", question_type="fact_lookup")]
    payload = _payload(annotations=annotations, question_type="fact_lookup")
    payload.update(overrides)
    _rejected(payload, f"final {field} is not the consensus or adjudicated value")


def test_writers_revalidate_items_mutated_in_place() -> None:
    item = BenchmarkItem.model_validate(_payload())
    item.should_refuse = True  # attribute writes skip pydantic validators
    with pytest.raises(ValueError, match="refusing to write an invalid item"):
        items_to_jsonl([item])


def test_adjudication_workflow_records_decided_labels_and_rejects_self_adjudication() -> None:
    candidate = BenchmarkItem.model_validate(
        _payload(
            split="dev",
            status="candidate",
            annotations=[_ann("a1"), _ann("a2", evidence_chunk_ids=["c-2"])],
        )
    )
    forged = adjudication_packet([candidate], "lead")
    forged["adjudicator_id"] = "a1"  # an edited packet must not slip through either
    forged["tasks"][0]["decision"].update(verdict="PASS", rationale="mine")
    with pytest.raises(AnnotationError, match=r"adjudicator must not be one of the item"):
        apply_adjudications([candidate], forged)
    packet = adjudication_packet([candidate], "lead")
    assert packet["schema"] == ADJUDICATION_SCHEMA
    packet["tasks"][0]["decision"].update(
        verdict="PASS", rationale="c-2 states the cap", evidence_chunk_ids=["c-2"]
    )
    (final,) = apply_adjudications([candidate], packet)
    assert final.adjudication is not None
    assert final.adjudication.evidence_chunk_ids == ["c-2"]
    assert final.evidence_chunk_ids == ["c-2"]
    promoted = BenchmarkItem.model_validate(
        final.model_dump(mode="json") | {"status": "accepted", "split": "test"}
    )
    assert promotion_errors(promoted) == []


def test_consensus_copies_every_agreed_label() -> None:
    candidate = BenchmarkItem.model_validate(
        _payload(
            split="dev",
            status="candidate",
            question_type=None,
            expected_answer_points=["旧答案"],
            annotations=[
                _ann("a1", question_type="fact_lookup"),
                _ann("a2", question_type="fact_lookup"),
            ],
        )
    )
    (updated,), changed = apply_consensus([candidate])
    assert changed == ["x"]
    assert updated.question_type == "fact_lookup"
    assert updated.expected_answer_points == ["二十万元"]


# --------------------------------------------------------------------------- #
# B6-01: accessible, verified and redistributable are separate, recorded facts
# --------------------------------------------------------------------------- #
def _doc(document_id: str = "d-1", **overrides: Any) -> SourceDocument:
    payload: dict[str, Any] = {
        "document_id": document_id,
        "text": "第一条 补贴最高二十万元。",
        "content_scope": "excerpt",
        "retrieved_from": "fixture",
    }
    payload.update(overrides)
    text = payload["text"]
    payload |= {"content_sha256": sha256_text(text), "char_count": len(text)}
    return SourceDocument.model_validate(payload)


def _record(check: str, checker: str = "reviewer-1", result: str = "ok") -> dict[str, Any]:
    return {
        "check": check,
        "result": result,
        "checked_at": "2026-12-01T00:00:00Z",
        "checker": checker,
        "method": "fixture",
    }


def test_defaults_block_release_and_name_every_missing_fact() -> None:
    blockers = release_blockers(_doc())
    assert blockers == [
        "source access not_checked",
        "source text unverified",
        "redistribution not_assessed",
        "sensitivity not_reviewed",
        "publisher missing",
        "retrieved_at missing",
    ]


def test_article_5_assessment_is_a_candidate_basis_not_an_approval() -> None:
    notice = register_document(
        document_id="n-1",
        text="川财规〔2025〕3号 关于印发补贴办法的通知",
        title="关于印发补贴办法的通知",
        content_scope=ContentScope.EXCERPT,
        retrieved_from="fixture",
    )
    assert notice.redistribution_status is RedistributionStatus.CANDIDATE_BASIS
    assert any(b.startswith("redistribution candidate_basis") for b in release_blockers(notice))


def test_a_reachable_page_is_not_permission_to_redistribute() -> None:
    reachable = _doc(
        access_status="reachable",
        source_verification="matched",
        verification_records=[_record("access"), _record("source_match")],
        publisher="四川省财政厅",
        retrieved_at="2026-12-01T00:00:00Z",
    )
    assert release_blockers(reachable) == [
        "redistribution not_assessed",
        "sensitivity not_reviewed",
    ]


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"access_status": "reachable"}, "needs an access record"),
        ({"source_verification": "matched"}, "needs a source_match record"),
        ({"published_on": "2025-01-01", "published_on_status": "verified"}, "date verification"),
        ({"redistribution_status": "approved"}, "redistribution_basis"),
        (
            {
                "redistribution_status": "approved",
                "redistribution_basis": "书面授权",
                "redistribution_approved_by": "counsel",
                "verification_records": [_record("redistribution", checker="someone-else")],
            },
            "signed by the approver",
        ),
        (
            {
                "sensitivity_review": "reviewed_clear",
                "verification_records": [_record("sensitivity", checker="automated-scan")],
            },
            "human reviewer",
        ),
    ],
)
def test_a_status_without_its_verification_record_is_rejected(
    overrides: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        _doc(**overrides)


def test_fully_cleared_document_is_releasable() -> None:
    cleared = _doc(
        access_status="reachable",
        source_verification="matched",
        redistribution_status="approved",
        redistribution_basis="书面授权 2026-11",
        redistribution_approved_by="counsel",
        sensitivity_review="reviewed_clear",
        publisher="四川省财政厅",
        retrieved_at="2026-12-01T00:00:00Z",
        verification_records=[
            _record("access"),
            _record("source_match"),
            _record("redistribution", checker="counsel"),
            _record("sensitivity"),
        ],
    )
    assert release_blockers(cleared) == []


def test_document_dates_are_calendar_dates() -> None:
    with pytest.raises(ValidationError, match="not a calendar date"):
        _doc(published_on="2024-02-30")


def test_sensitive_pattern_screen_reports_hits_without_clearing() -> None:
    hits = sensitive_pattern_hits("联系人：张三先生，电话13812345678，身份证110101199003071234")
    assert hits == {
        "mobile_number": 1,
        "id_card_number": 1,
        "long_digit_run": 1,  # the ID number is also a long digit run
        "contact_label": 1,
        "honorific_name": 1,
    }
    assert sensitive_pattern_hits("第一条 补贴最高二十万元。") == {}


def test_metadata_view_carries_no_text_and_external_texts_are_hash_checked(
    tmp_path: Path,
) -> None:
    documents = [_doc("d-1"), _doc("d-2", text="第二条 申报截止日期另行通知。")]
    metadata = metadata_to_jsonl(documents)
    assert "补贴最高" not in metadata and "申报截止" not in metadata
    corpus_dir = tmp_path / "data/evaluation/corpus"
    external = tmp_path / "data/external/corpus"
    corpus_dir.mkdir(parents=True)
    external.mkdir(parents=True)
    texts = texts_to_jsonl(documents)
    (external / "texts.jsonl").write_text(texts, encoding="utf-8")
    (corpus_dir / "documents.metadata.jsonl").write_text(metadata, encoding="utf-8")
    manifest = CorpusManifest(
        corpus_id="fixture",
        version="1.1.0",
        corpus_version=corpus_version(documents),
        documents_file="../../external/corpus/texts.jsonl",
        documents_sha256=sha256_text(texts),
        document_count=2,
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        text_distribution="external_input",
        metadata_file="documents.metadata.jsonl",
        metadata_sha256=sha256_text(metadata),
    )
    manifest_path = corpus_dir / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(), encoding="utf-8")
    loaded = load_external_corpus(manifest_path)
    assert [doc.text for doc in loaded] == [doc.text for doc in documents]

    (external / "texts.jsonl").write_text(texts.replace("二十万元", "三十万元"), encoding="utf-8")
    with pytest.raises(CorpusInputError, match="not the pinned"):
        load_external_corpus(manifest_path)
    (external / "texts.jsonl").unlink()
    with pytest.raises(CorpusInputError, match="not found"):
        load_external_corpus(manifest_path)


# --------------------------------------------------------------------------- #
# B6-03: temporal and family leakage use every document and the registry
# --------------------------------------------------------------------------- #
def _cand(item_id: str, documents: list[str], **overrides: Any) -> BenchmarkItem:
    payload: dict[str, Any] = {
        "item_id": item_id,
        "question": f"关于{item_id}的规定是什么，适用于哪些{item_id}主体",
        "split": "dev",
        "provenance": "llm_generated",
        "status": "candidate",
        "should_refuse": False,
        "expected_answer_points": ["答案"],
        "evidence_chunk_ids": [f"c-{item_id}"],
        "source_document_ids": documents,
    }
    payload.update(overrides)
    return BenchmarkItem.model_validate(payload)


def _registry(**dates: str | None) -> dict[str, SourceDocument]:
    return {name: _doc(name, text=f"{name} 文本", published_on=day) for name, day in dates.items()}


def test_item_combining_old_and_post_cutoff_documents_is_excluded() -> None:
    registry = _registry(old="2023-01-01", new="2025-02-01", other="2023-05-01")
    items = [_cand("mixed", ["old", "new"], published_on="2023-01-01"), _cand("plain", ["other"])]
    assigned, excluded = assign_temporal_splits(
        items, seed="s", cutoff="2024-01-01", documents=registry
    )
    assert excluded == {"straddles_cutoff": ["mixed"]}
    assert [item.item_id for item in assigned] == ["plain"]
    assert assigned[0].split in {Split.TRAIN, Split.DEV}


def test_the_evidence_document_counts_not_only_the_first_source() -> None:
    # The item's own published_on is the first source's date; its evidence
    # comes from the second, post-cutoff source.
    registry = _registry(old="2023-01-01", new="2025-02-01")
    span = {"document_id": "new", "start": 0, "end": 3, "quote": "new"}
    item = _cand("spanned", ["old", "new"], evidence_spans=[span], published_on="2023-01-01")
    assert item_document_ids(item) == ["new", "old"]
    assert temporal_side(item, date(2024, 1, 1), registry) is TemporalSide.STRADDLES


@pytest.mark.parametrize(
    ("registry", "side"),
    [
        ({"d": None}, TemporalSide.UNDATED),
        ({}, TemporalSide.UNREGISTERED),
    ],
)
def test_missing_dates_and_unregistered_documents_are_never_placed(
    registry: dict[str, str | None], side: TemporalSide
) -> None:
    documents = _registry(**registry)
    item = _cand("i", ["d"])
    assert temporal_side(item, date(2024, 1, 1), documents) is side
    assigned, excluded = assign_temporal_splits(
        [item], seed="s", cutoff="2024-01-01", documents=documents
    )
    assert assigned == [] and excluded == {side.value: ["i"]}


def test_uncertain_dates_are_excluded() -> None:
    documents = {"d": _doc("d", published_on="2023-05-01", published_on_status="uncertain")}
    assert temporal_side(_cand("i", ["d"]), date(2024, 1, 1), documents) is TemporalSide.UNCERTAIN


def test_without_a_registry_multi_document_items_cannot_be_placed() -> None:
    item = _cand("i", ["a", "b"], published_on="2023-01-01")
    _, excluded = assign_temporal_splits([item], seed="s", cutoff="2024-01-01")
    assert excluded == {"multi_document_dates_unknown": ["i"]}


@pytest.mark.parametrize("cutoff", ["2024-13-45", "2024-02-30", "2024-1-1", "20240101"])
def test_cutoff_must_be_a_calendar_date(cutoff: str) -> None:
    with pytest.raises(ValueError, match="cutoff"):
        assign_temporal_splits([_cand("i", ["d"])], seed="s", cutoff=cutoff)


def test_post_cutoff_items_that_cannot_enter_test_are_excluded_not_moved_to_dev() -> None:
    documents = _registry(new="2025-02-01")
    assigned, excluded = assign_temporal_splits(
        [_cand("late", ["new"])], seed="s", cutoff="2024-01-01", documents=documents
    )
    assert assigned == []
    assert excluded == {"not_test_eligible": ["late"]}


def test_component_with_any_cross_cutoff_member_is_excluded_whole() -> None:
    # "early" is before the cutoff but shares a document with "mixed".
    registry = _registry(old="2023-01-01", new="2025-02-01")
    items = [_cand("early", ["old"]), _cand("mixed", ["old", "new"])]
    assigned, excluded = assign_temporal_splits(
        items, seed="s", cutoff="2024-01-01", documents=registry
    )
    assert assigned == []
    assert excluded == {"straddles_cutoff": ["early", "mixed"]}


def test_registry_families_and_shared_evidence_link_items() -> None:
    registry = {
        "v1": _doc("v1", text="旧版办法", document_family="subsidy-rules"),
        "v2": _doc("v2", text="新版办法", document_family="subsidy-rules"),
    }
    items = [_cand("a", ["v1"]), _cand("b", ["v2"]), _cand("c", ["x"])]
    assert len(leakage_groups(items)) == 3
    grouped = leakage_groups(items, documents=registry)
    assert sorted(sorted(i.item_id for i in g) for g in grouped.values()) == [["a", "b"], ["c"]]
    shared_chunk = [_cand("p", ["x1"], evidence_chunk_ids=["k"]), _cand("q", ["x2"])]
    shared_chunk[1] = shared_chunk[1].model_copy(update={"evidence_chunk_ids": ["k"]})
    assert len(leakage_groups(shared_chunk)) == 1


def test_checks_use_every_document_date_and_the_registry_family() -> None:
    registry = {
        "old": _doc("old", text="旧", published_on="2023-01-01", document_family="f"),
        "new": _doc("new", text="新", published_on="2025-02-01", document_family="f"),
    }
    items = [
        _cand("mixed", ["old", "new"], split="train", published_on="2023-01-01"),
        _cand("sibling", ["new"], split="dev", document_family="other-family"),
    ]
    report = run_checks(items, temporal_cutoff="2024-01-01", documents=registry).as_dict()
    temporal = [e for e in report["errors"] if e["check"] == "temporal"]
    assert {e["item_id"]: e["side"] for e in temporal} == {
        "mixed": "straddles_cutoff",
        "sibling": "after",
    }
    messages = {e["message"] for e in report["errors"]}
    assert "item document_family disagrees with the registry" in messages
    assert "document family spans multiple splits" in messages


def test_spans_pinned_by_hash_verify_and_hydrate_from_the_corpus() -> None:
    document = _doc("d-1")
    span = EvidenceSpan(document_id="d-1", start=4, end=10, quote=document.text[4:10])
    item = _cand("h", ["d-1"], evidence_spans=[span.model_dump()])
    (redacted,) = redact_spans([item])
    assert redacted.evidence_spans is not None
    (pinned,) = redacted.evidence_spans
    assert pinned.quote is None and pinned.quote_sha256 == sha256_text(document.text[4:10])
    assert verify_spans([redacted], {"d-1": document}) == []
    (hydrated,) = hydrate_spans([redacted], {"d-1": document})
    assert hydrated.evidence_spans is not None
    assert hydrated.evidence_spans[0].quote == document.text[4:10]
    drifted = _doc("d-1", text="第一条 补贴最高三十万元。")
    assert verify_spans([redacted], {"d-1": drifted})[0]["problem"] == "quote_mismatch"
    with pytest.raises(ValueError, match="do not match the corpus"):
        hydrate_spans([redacted], {"d-1": drifted})
    with pytest.raises(ValidationError, match="needs a quote or a quote_sha256"):
        EvidenceSpan(document_id="d-1", start=0, end=2)
    with pytest.raises(ValidationError, match="does not match quote_sha256"):
        EvidenceSpan(document_id="d-1", start=0, end=2, quote="补贴", quote_sha256="0" * 64)


# --------------------------------------------------------------------------- #
# B6-04: shortcut statistics respect the dependency structure
# --------------------------------------------------------------------------- #
def test_group_permutation_moves_whole_label_vectors_between_equal_sized_groups() -> None:
    import random

    labels = [True, False, True, True, False, False, True]
    groups = ["a", "a", "b", "b", "c", "c", "d"]
    for seed in range(20):
        permuted = exchangeable_group_permutation(labels, groups, random.Random(seed))
        vectors = sorted(tuple(permuted[i] for i in (j, j + 1)) for j in (0, 2, 4))
        assert vectors == sorted([(True, False), (True, True), (False, False)])
        assert permuted[6] is True  # the only size-1 group cannot move


def test_correlated_groups_give_no_item_level_significance() -> None:
    # Ten groups of distinct sizes; the label is constant within a group and
    # carried by a group-specific word. Item permutation calls this highly
    # significant; group permutation has nothing exchangeable to permute.
    texts, labels, groups = [], [], []
    for group in range(10):
        for member in range(group + 1):
            texts.append(f"词{group}号 问题 {member}")
            labels.append(group % 2 == 0)
            groups.append(f"g{group}")
    item = shortcut_test(texts, labels, groups, permutations=50, permutation="item")
    group = shortcut_test(texts, labels, groups, permutations=50)
    assert item["p_value_status"] == "exploratory"
    assert group["p_value_status"] == "not_testable" and group["p_value"] is None
    assert group["p_value_floor"] == pytest.approx(1 / 51)


def test_cluster_bootstrap_is_wider_than_wilson_for_clustered_hits() -> None:
    hits = [True] * 30 + [False] * 30
    groups = [f"g{index // 10}" for index in range(60)]
    low, high = cluster_bootstrap_interval(hits, groups, resamples=500)
    assert high - low > 0.4  # six clusters, perfectly correlated within
    independent = shortcut_test(
        [f"q{index}" for index in range(60)],
        hits,
        [f"i{index}" for index in range(60)],
        permutations=5,
    )
    wilson_low, wilson_high = independent["accuracy_wilson95"]
    assert wilson_high - wilson_low < 0.4


def test_cv_majority_uses_training_folds_only() -> None:
    labels = ["a", "a", "b", "b"]
    assert cv_majority_accuracy(labels, ["g1", "g1", "g2", "g2"], folds=2) == 0.0


def test_policy_names_are_counted_with_or_without_title_marks() -> None:
    titles = {
        "d1": (
            "甲发展部 乙能源局关于印发 " "《丙类设施规模化建设专项行动方案 （2031—2033年）》的通知"
        ),
        "d2": "关于印发《甲省采购评审专家管理办法》的通知",
    }
    items = [
        _cand("plain", ["d1"], question="丙类设施规模化建设专项行动方案是哪些部门印发的"),
        _cand("marked", ["d2"], question="《甲省采购评审专家管理办法》何时实施"),
        _cand("other", ["d2"], question="评审专家的劳务报酬怎么算"),
        _cand("untitled", ["d9"], question="这项补贴何时发放"),
    ]
    assert title_mentions(items)["questions_with_book_title"] == 1
    names = policy_name_mentions(items, titles)
    assert names["questions_naming_source_policy"] == 2
    assert names["named_without_book_title_marks"] == 1
    assert names["items_with_registered_title"] == 3
    assert core_title(titles["d2"]) == "甲省采购评审专家管理办法"
