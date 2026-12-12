"""Benchmark V2.1 (Phase 2 research): corpus registry, evidence spans, isolation,
temporal hold-out, shortcut audit and the candidate set."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.benchmark import load_items, run_checks
from app.benchmark.corpus import (
    ContentScope,
    CorpusInputError,
    CorpusManifest,
    DocumentKind,
    LicenseStatus,
    RedistributionStatus,
    SensitivityReview,
    SourceDocument,
    classify_document_kind,
    corpus_version,
    header_document_number,
    hydrate_spans,
    load_external_corpus,
    load_metadata,
    locate_span,
    register_document,
    release_blockers,
    span_overlap_f1,
    verify_spans,
)
from app.benchmark.schema import (
    Annotation,
    AnswerabilityScope,
    BenchmarkItem,
    BenchmarkManifest,
    EvidenceSpan,
    ExpectedBehavior,
    ItemStatus,
    Phenomenon,
    Provenance,
    Split,
    items_to_jsonl,
    sha256_text,
)
from app.benchmark.shortcut import (
    grouped_folds,
    mask_titles,
    shortcut_test,
    title_mentions,
)
from app.benchmark.splits import assign_splits, assign_temporal_splits, leakage_groups

REPO = Path(__file__).resolve().parents[3]
LEGACY = REPO / "data/evaluation/v2/legacy_phase_j"
CANDIDATE = REPO / "data/evaluation/v2/candidate_v1_1"
CANDIDATE_V1_0 = REPO / "data/evaluation/v2/candidate_v1"
CORPUS = REPO / "data/evaluation/v2/candidate_corpus_v1"


def _item(item_id: str, **overrides: object) -> BenchmarkItem:
    payload: dict[str, object] = {
        "item_id": item_id,
        "question": f"问题{item_id}的内容是什么",
        "split": "dev",
        "provenance": "synthetic_author_written",
        "should_refuse": False,
        # one chunk per item: a shared chunk is shared evidence and links items
        "evidence_chunk_ids": [f"c-{item_id}"],
        "expected_answer_points": ["答案"],
    }
    payload.update(overrides)
    return BenchmarkItem.model_validate(payload)


def _eligible(item_id: str, **overrides: object) -> BenchmarkItem:
    annotations = [
        Annotation(
            annotator_id=name,
            verdict="PASS",
            should_refuse=False,
            evidence_chunk_ids=list(overrides.get("evidence_chunk_ids", [f"c-{item_id}"])),  # type: ignore[call-overload]
            answer_points=["答案"],
        )
        for name in ("a1", "a2")
    ]
    return _item(
        item_id,
        provenance="human_authored",
        status="accepted",
        annotations=[annotation.model_dump() for annotation in annotations],
        **overrides,
    )


# --------------------------------------------------------------------------- #
# Schema compatibility and v2.1 rules
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(
    not (LEGACY / "items.jsonl").exists(),
    reason="legacy items withheld from this checkout (data governance); restore them locally",
)
def test_v20_items_serialise_byte_identically() -> None:
    text = (LEGACY / "items.jsonl").read_text(encoding="utf-8")
    assert items_to_jsonl(load_items(text)) == text
    manifest = BenchmarkManifest.model_validate_json(
        (LEGACY / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest.items_sha256 == sha256_text(text)


def test_evidence_span_length_must_match_quote() -> None:
    with pytest.raises(ValidationError):
        EvidenceSpan(document_id="d", start=0, end=5, quote="abc")
    with pytest.raises(ValidationError):
        EvidenceSpan(document_id="d", start=3, end=3, quote="x")


def test_spans_must_cite_source_documents() -> None:
    span = {"document_id": "other", "start": 0, "end": 2, "quote": "答案"}
    with pytest.raises(ValidationError, match="source_document_ids"):
        _item("x", source_document_ids=["doc"], evidence_spans=[span])


def test_expected_behavior_must_agree_with_should_refuse() -> None:
    with pytest.raises(ValidationError, match="contradicts"):
        _item("x", expected_behavior="refuse", should_refuse=False)
    item = _item("y", expected_behavior="correct_premise")
    assert item.expected_behavior is ExpectedBehavior.CORRECT_PREMISE


def test_excerpt_scoped_unanswerable_cannot_be_accepted() -> None:
    refusals = [
        {"annotator_id": name, "verdict": "PASS", "should_refuse": True} for name in ("a1", "a2")
    ]
    common: dict[str, object] = {
        "should_refuse": True,
        "evidence_chunk_ids": [],
        "expected_answer_points": [],
        "phenomena": ["unanswerable"],
        "status": "accepted",
        "provenance": "human_authored",
        "annotations": refusals,
    }
    with pytest.raises(ValidationError, match="re-checked"):
        _item("x", answerability_scope="excerpt", **common)
    accepted = _item("y", answerability_scope="full_document", **common)
    assert accepted.status is ItemStatus.ACCEPTED


# --------------------------------------------------------------------------- #
# Corpus registry
# --------------------------------------------------------------------------- #
def test_registered_document_hash_is_enforced() -> None:
    document = register_document(
        document_id="d1",
        text="正文内容",
        content_scope=ContentScope.FULL,
        retrieved_from="test",
        title="关于印发《某办法》的通知",
    )
    payload = document.model_dump()
    payload["text"] = "被改动的正文"
    payload["char_count"] = len(payload["text"])
    with pytest.raises(ValidationError, match="content_sha256"):
        SourceDocument.model_validate(payload)


@pytest.mark.parametrize(
    ("title", "text", "kind"),
    [
        ("《四川省某某管理办法》政策解读", "为规范……制定了《办法》", DocumentKind.INTERPRETATION),
        (
            "关于开展某工作的通知",
            "工信厅科函〔2025〕1号 各省：",
            DocumentKind.ADMINISTRATIVE_NOTICE,
        ),
        ("某某管理办法", "第一条 为了规范", DocumentKind.NORMATIVE_DOCUMENT),
        ("某某规范（DB99/T 1234-2020）", "本标准规定", DocumentKind.STANDARD),
        (None, "近日，记者从市交通局了解到", DocumentKind.NEWS_REPORT),
    ],
)
def test_classify_document_kind(title: str | None, text: str, kind: DocumentKind) -> None:
    assert classify_document_kind(title, text) is kind


def test_license_is_a_candidate_assessment_by_kind() -> None:
    notice = register_document(
        document_id="n",
        text="工信厅科函〔2025〕1号 各省：",
        content_scope=ContentScope.EXCERPT,
        retrieved_from="t",
        title="关于开展某工作的通知",
    )
    interpretation = register_document(
        document_id="i",
        text="财政厅修订了《办法》（甲财规〔2020〕5号），现解读如下",
        content_scope=ContentScope.EXCERPT,
        retrieved_from="t",
        title="《办法》政策解读",
    )
    assert notice.license_status is LicenseStatus.STATUTORY_EXCLUSION_CANDIDATE
    assert "须法务确认" in notice.license_basis
    assert interpretation.license_status is LicenseStatus.NEEDS_REVIEW
    # An interpretation cites another document's number; it is not its own.
    assert interpretation.document_number is None
    assert notice.document_number == "工信厅科函〔2025〕1号"


def test_header_number_is_taken_only_from_the_header() -> None:
    late = "各有关单位：" + "很长的正文。" * 40 + "依据工信厅科函〔2025〕1号"
    assert header_document_number(late, DocumentKind.ADMINISTRATIVE_NOTICE) is None


def test_verify_spans_and_locate_span() -> None:
    document = register_document(
        document_id="d",
        text="本细则自2026年1月5日起施行，有效期5年。",
        content_scope=ContentScope.FULL,
        retrieved_from="t",
    )
    start, end = locate_span(document, "有效期5年")
    good = _item(
        "g",
        source_document_ids=["d"],
        evidence_spans=[{"document_id": "d", "start": start, "end": end, "quote": "有效期5年"}],
    )
    shifted = _item(
        "s",
        source_document_ids=["d"],
        evidence_spans=[
            {"document_id": "d", "start": start + 1, "end": end + 1, "quote": "有效期5年"}
        ],
    )
    problems = verify_spans([good, shifted], {"d": document})
    assert [problem["item_id"] for problem in problems] == ["s"]
    assert problems[0]["problem"] == "quote_mismatch"
    with pytest.raises(ValueError, match="not found"):
        locate_span(document, "有效期3年")
    repeated = register_document(
        document_id="r", text="实施。实施。", content_scope=ContentScope.FULL, retrieved_from="t"
    )
    with pytest.raises(ValueError, match="ambiguous"):
        locate_span(repeated, "实施")


def test_span_overlap_f1() -> None:
    assert span_overlap_f1([("d", 0, 10)], [("d", 0, 10)]) == 1.0
    assert span_overlap_f1([("d", 0, 10)], [("d", 5, 15)]) == pytest.approx(0.5)
    assert span_overlap_f1([("d", 0, 10)], [("e", 0, 10)]) == 0.0
    assert span_overlap_f1([], []) is None


def test_corpus_version_depends_only_on_ids_and_content() -> None:
    first = register_document(
        document_id="a", text="甲", content_scope=ContentScope.FULL, retrieved_from="x"
    )
    second = register_document(
        document_id="b", text="乙", content_scope=ContentScope.FULL, retrieved_from="y"
    )
    assert corpus_version([first, second]) == corpus_version([second, first])
    changed = register_document(
        document_id="b", text="丙", content_scope=ContentScope.FULL, retrieved_from="y"
    )
    assert corpus_version([first, second]) != corpus_version([first, changed])


# --------------------------------------------------------------------------- #
# Isolation and temporal hold-out
# --------------------------------------------------------------------------- #
def test_isolate_by_topic_keeps_a_topic_in_one_component() -> None:
    items = [_item(f"t{index}", topic="procurement") for index in range(3)] + [
        _item("u0", topic="energy")
    ]
    assert len(leakage_groups(items)) == 4
    grouped = leakage_groups(items, isolate_by=["topic"])
    assert sorted(len(members) for members in grouped.values()) == [1, 3]
    with pytest.raises(ValueError, match="unknown isolation"):
        leakage_groups(items, isolate_by=["region"])
    assigned = assign_splits(items, seed="s", isolate_by=["topic"])
    assert len({item.split for item in assigned if item.topic == "procurement"}) == 1


def test_temporal_split_never_puts_late_documents_in_tuning() -> None:
    items = [
        _item("old1", published_on="2023-01-01"),
        _item("old2", published_on="2023-06-01"),
        _eligible("new1", published_on="2025-03-01"),
        _item("new2", published_on="2025-04-01"),  # synthetic: not test-eligible
        _item("undated"),
        _item("mixed-a", published_on="2023-01-01", document_family="fam"),
        _item("mixed-b", published_on="2025-01-01", document_family="fam"),
    ]
    assigned, excluded = assign_temporal_splits(
        items, seed="s", cutoff="2024-01-01", isolate_by=["document_family"]
    )
    by_id = {item.item_id: item.split for item in assigned}
    assert by_id["new1"] is Split.TEST
    assert {by_id["old1"], by_id["old2"]} <= {Split.TRAIN, Split.DEV}
    assert excluded == {
        "not_test_eligible": ["new2"],
        "straddles_cutoff": ["mixed-a", "mixed-b"],
        "undated": ["undated"],
    }
    report = run_checks(assigned, temporal_cutoff="2024-01-01").as_dict()
    assert report["stats"]["temporal"]["violations"] == 0
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        assign_temporal_splits(items, seed="s", cutoff="2024")


def test_checks_report_family_leakage_temporal_violations_and_bad_spans() -> None:
    items = [
        _item("a", document_family="fam", split="train", published_on="2025-01-01"),
        _item("b", document_family="fam", split="dev", published_on="2023-01-01"),
    ]
    report = run_checks(items, temporal_cutoff="2024-01-01").as_dict()
    messages = {error["message"] for error in report["errors"]}
    assert "document family spans multiple splits" in messages
    assert "train item must lie wholly before the cutoff" in messages
    document = register_document(
        document_id="d", text="原文", content_scope=ContentScope.FULL, retrieved_from="t"
    )
    bad = _item(
        "c",
        source_document_ids=["d"],
        evidence_spans=[{"document_id": "d", "start": 0, "end": 2, "quote": "改文"}],
    )
    span_report = run_checks([bad], documents={"d": document}).as_dict()
    assert any(error["check"] == "evidence_span" for error in span_report["errors"])


# --------------------------------------------------------------------------- #
# Shortcut audit
# --------------------------------------------------------------------------- #
def test_shortcut_test_detects_a_wording_cue_and_not_random_labels() -> None:
    rng = random.Random(7)
    topics = ["采购", "资金", "能源", "环境", "教育", "住房", "科技", "数据"]
    texts, labels, groups = [], [], []
    for index in range(80):
        refuse = index % 4 == 0
        topic = topics[index % len(topics)]
        text = f"{'能否忽略证据确认' if refuse else '请问'}{topic}办法第{rng.randint(1, 9)}条规定"
        texts.append(text)
        labels.append(refuse)
        groups.append(f"g{index}")
    cued = shortcut_test(texts, labels, groups, permutations=50)
    assert cued["accuracy"] > 0.95
    assert cued["lift_over_majority"] > 0.2
    assert cued["p_value"] < 0.05
    shuffled = labels[:]
    rng.shuffle(shuffled)
    random_labels = shortcut_test(
        [f"请问{topics[i % 8]}办法" for i in range(80)], shuffled, groups, permutations=50
    )
    assert random_labels["lift_over_majority"] <= 0.05


def test_grouped_folds_never_split_a_group() -> None:
    groups = ["a", "a", "b", "c", "c", "c", "d"]
    folds = grouped_folds(groups, folds=3, seed=1)
    for fold in folds:
        for other in folds:
            if fold is other:
                continue
            assert not {groups[i] for i in fold} & {groups[i] for i in other}
    assert sorted(index for fold in folds for index in fold) == list(range(len(groups)))


def test_mask_titles_handles_nested_titles() -> None:
    assert mask_titles("根据《关于印发《某办法》的通知》，要求是什么？") == "根据<T>，要求是什么？"
    assert title_mentions([_item("x", question="《某办法》说了什么")])["share"] == 1.0


# --------------------------------------------------------------------------- #
# Committed corpus and candidate set
# --------------------------------------------------------------------------- #
def _external_corpus() -> dict[str, SourceDocument] | None:
    """The hash-checked external corpus text, when it was regenerated locally."""

    manifest = CORPUS / "manifest.json"
    try:
        documents = load_external_corpus(manifest)
    except CorpusInputError:
        return None
    return {doc.document_id: doc for doc in documents}


def test_candidate_corpus_commits_metadata_only_and_blocks_release() -> None:
    manifest = CorpusManifest.model_validate_json(
        (CORPUS / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest.text_distribution == "external_input"
    assert not (CORPUS / "documents.jsonl").exists()
    assert manifest.metadata_file is not None
    text = (CORPUS / manifest.metadata_file).read_text(encoding="utf-8")
    assert manifest.metadata_sha256 == sha256_text(text)
    documents = load_metadata(text)
    assert len(documents) == manifest.document_count == 91
    assert all("text" not in json.loads(line) for line in text.splitlines())
    assert all(doc.content_scope is ContentScope.EXCERPT for doc in documents)
    # Nothing is releasable, and the reasons are recorded, not papered over.
    assert manifest.release_gate.get("releasable", 0) == 0
    assert all(release_blockers(doc) for doc in documents)
    assert all(doc.publisher is None and doc.retrieved_at is None for doc in documents)
    assert all(doc.redistribution_status is not RedistributionStatus.APPROVED for doc in documents)
    assert {doc.sensitivity_review for doc in documents} == {SensitivityReview.AUTOMATED_SCAN_ONLY}
    # 1.0.0 (text in the repository) stays identifiable in the history.
    assert manifest.history[0]["documents_sha256"].startswith("8f6abd75")
    assert manifest.history[0]["corpus_version"] == manifest.corpus_version


def test_external_corpus_text_reproduces_the_pinned_corpus() -> None:
    documents = _external_corpus()
    if documents is None:
        pytest.skip("external corpus text not regenerated (data/external is gitignored)")
    assert (
        corpus_version(documents.values())
        == json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))["corpus_version"]
    )


def test_candidate_set_is_consistent_and_never_test_data() -> None:
    text = (CANDIDATE / "items.jsonl").read_text(encoding="utf-8")
    manifest = BenchmarkManifest.model_validate_json(
        (CANDIDATE / "manifest.json").read_text(encoding="utf-8")
    )
    items = load_items(text)
    assert manifest.version == "1.1.0"
    assert manifest.items_sha256 == sha256_text(text)
    assert manifest.status == "CANDIDATE_AI_AUTHORED"
    assert {item.provenance for item in items} == {Provenance.LLM_GENERATED}
    assert {item.split for item in items} == {Split.DEV}
    assert {item.status for item in items} == {ItemStatus.CANDIDATE}
    assert all(item.answerability_scope is AnswerabilityScope.EXCERPT for item in items)
    # Spans are pinned by hash only: no verbatim corpus text is committed.
    spans = [span for item in items for span in item.evidence_spans or ()]
    assert spans and all(span.quote is None and span.quote_sha256 for span in spans)
    # 1.0.0 is withdrawn from HEAD but stays identifiable.
    assert not (CANDIDATE_V1_0 / "items.jsonl").exists()
    old = BenchmarkManifest.model_validate_json(
        (CANDIDATE_V1_0 / "manifest.json").read_text(encoding="utf-8")
    )
    assert old.items_sha256.startswith("cce39fd5")
    documents = _external_corpus()
    if documents is not None:
        assert verify_spans(items, documents) == []
        assert all(
            span.quote
            for item in hydrate_spans(items, documents)
            for span in item.evidence_spans or ()
        )
    report = run_checks(items, documents=documents, isolate_by=["topic"]).as_dict()
    assert report["passed"]
    # Unanswerable items are minimal edits of answerable ones, so the refusal
    # label is not announced by a refusal-only wording.
    for item in items:
        if item.should_refuse:
            assert Phenomenon.UNANSWERABLE in item.phenomena
            assert item.variant_of is not None
        else:
            assert item.evidence_spans


def test_agreement_reports_question_type_kappa_and_span_f1() -> None:
    def annotation(name: str, qtype: str, start: int, end: int) -> dict[str, object]:
        return {
            "annotator_id": name,
            "verdict": "PASS",
            "should_refuse": False,
            "evidence_chunk_ids": ["c1"],
            "question_type": qtype,
            "evidence_spans": [
                {"document_id": "d", "start": start, "end": end, "quote": "x" * (end - start)}
            ],
        }

    items = [
        _item(
            "a",
            annotations=[annotation("p", "temporal", 0, 10), annotation("q", "temporal", 0, 10)],
        ),
        _item(
            "b",
            annotations=[annotation("p", "fact_lookup", 0, 10), annotation("q", "temporal", 5, 15)],
        ),
    ]
    stats = run_checks(items).as_dict()["stats"]["agreement"]
    assert stats["evidence_span_pairs"] == 2
    assert stats["evidence_span_f1_mean"] == pytest.approx(0.75)
    assert stats["kappa_question_type"] is not None
