"""Research-integrity regressions for Benchmark V2 (review round 2, PR #6).

B6-01: public accessibility, source verification and a redistribution basis
are separate statuses, each backed by a verification record; the release gate
names what is missing, and unreleased text is an external, hash-pinned input.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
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
from app.benchmark.corpus import (
    ContentScope,
    CorpusInputError,
    CorpusManifest,
    RedistributionStatus,
    SourceDocument,
    corpus_version,
    load_external_corpus,
    metadata_to_jsonl,
    register_document,
    release_blockers,
    sensitive_pattern_hits,
    texts_to_jsonl,
)
from app.benchmark.schema import (
    BenchmarkItem,
    Split,
    items_to_jsonl,
    load_items,
    promotion_errors,
    sha256_text,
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
    with pytest.raises(AnnotationError, match="adjudicator also annotated"):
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
