"""NLI verifier plumbing (claim extraction, premises, label mapping, aggregation).

These tests use a toy backend whose "entailment" is substring containment.
They test the adapter's logic only and say nothing about how any real NLI
model performs; no model is run in this repository's test suite.
"""

from __future__ import annotations

import pytest

from app.rag.verification import (
    CompositeAnswerVerifier,
    EntailmentScores,
    VerificationInput,
)
from app.rag.verification.nli import (
    NLIClaimVerifier,
    NLIThresholds,
    SentenceClaimExtractor,
    TransformersNLIBackend,
    build_premises,
    label_indices,
    scores_from_probabilities,
)
from app.retrieval.models import RetrievalHit


class SubstringBackend:
    """Toy backend: entails iff the hypothesis (minus final punctuation) is a
    substring of the premise; "contradicts" iff the premise contains a marker."""

    name = "toy-substring"

    def __init__(self, contradiction_marker: str | None = None) -> None:
        self.marker = contradiction_marker
        self.pairs: list[tuple[str, str]] = []

    async def score(self, premise: str, hypothesis: str) -> EntailmentScores:
        self.pairs.append((premise, hypothesis))
        if hypothesis.rstrip("。") in premise:
            return EntailmentScores(0.9, 0.05, 0.05)
        if self.marker is not None and self.marker in premise:
            return EntailmentScores(0.05, 0.05, 0.9)
        return EntailmentScores(0.1, 0.8, 0.1)


def hit(chunk_id: str, content: str) -> RetrievalHit:
    return RetrievalHit(chunk_id, "d", content, "", "https://example.gov", 1.0)


def request(answer: str, *contents: str) -> VerificationInput:
    hits = [hit(f"c{index}", content) for index, content in enumerate(contents)]
    # VerificationInput prefixes the (empty) title and a newline to each text.
    return VerificationInput(query="q", answer=answer, cited_hits=tuple(hits))


def test_claim_extractor_drops_preambles_and_fragments() -> None:
    claims = SentenceClaimExtractor().extract(
        "根据检索到的官方文件：企业须在本市注册。补助50万元；好"
    )
    assert [claim.text for claim in claims] == ["企业须在本市注册", "补助50万元"]
    assert [claim.index for claim in claims] == [0, 1]


def test_premises_cover_sentences_windows_chunks_and_all_documents() -> None:
    premises = build_premises(["甲。乙。丙。", "丁。"], window=2)
    assert premises == (
        "甲。",
        "乙。",
        "丙。",
        "甲。乙。",
        "乙。丙。",
        "甲。乙。丙。",
        "丁。",
        "甲。乙。丙。\n丁。",
    )
    assert all(len(p) <= 3 for p in build_premises(["一二三四五六"], max_chars=3))


def test_label_mapping_handles_common_model_conventions() -> None:
    assert label_indices({0: "ENTAILMENT", 1: "NEUTRAL", 2: "CONTRADICTION"}) == {
        "entailment": 0,
        "neutral": 1,
        "contradiction": 2,
    }
    assert label_indices({"0": "contradiction", "1": "entailment", "2": "neutral"}) == {
        "contradiction": 0,
        "entailment": 1,
        "neutral": 2,
    }
    two_class = label_indices({0: "entailment", 1: "not_entailment"})
    assert two_class == {"entailment": 0, "neutral": 1}
    assert scores_from_probabilities([0.7, 0.3], two_class) == EntailmentScores(0.7, 0.3, 0.0)
    with pytest.raises(ValueError, match="entailment"):
        label_indices({0: "LABEL_0", 1: "LABEL_1"})


@pytest.mark.asyncio
async def test_all_claims_must_be_entailed() -> None:
    verifier = NLIClaimVerifier(SubstringBackend())
    accepted = await verifier.verify(
        request("企业须在本市注册。", "企业须在本市注册。补助50万元。")
    )
    assert accepted.accepted and accepted.reason == "all_claims_entailed"
    rejected = await verifier.verify(
        request("企业须在本市注册。另有房租减免。", "企业须在本市注册。补助50万元。")
    )
    assert not rejected.accepted
    assert rejected.reason == "claim_not_supported:nli"
    assert [v.label.value for v in rejected.claim_verdicts] == ["supported", "not_supported"]


@pytest.mark.asyncio
async def test_contradiction_needs_no_entailing_premise() -> None:
    verifier = NLIClaimVerifier(SubstringBackend(contradiction_marker="不得"))
    result = await verifier.verify(request("项目可以重复申报。", "项目不得重复申报。"))
    assert not result.accepted
    assert result.reason == "claim_contradicted:nli"


@pytest.mark.asyncio
async def test_cross_document_claim_uses_the_joined_premise() -> None:
    class AllCharactersBackend:
        """Toy: entails iff every character of the claim occurs in the premise."""

        name = "toy-characters"

        def __init__(self) -> None:
            self.premises: set[str] = set()

        async def score(self, premise: str, hypothesis: str) -> EntailmentScores:
            self.premises.add(premise)
            if set(hypothesis.rstrip("。")) <= set(premise):
                return EntailmentScores(0.9, 0.05, 0.05)
            return EntailmentScores(0.1, 0.8, 0.1)

    backend = AllCharactersBackend()
    single = NLIClaimVerifier(backend)
    # "甲乙" needs both documents; neither alone contains both characters.
    result = await single.verify(request("甲乙。", "甲。", "乙。"))
    assert result.accepted, result.as_dict()
    assert any("甲" in premise and "乙" in premise for premise in backend.premises)
    assert result.metadata["premises"] == len(backend.premises)
    one_document = await NLIClaimVerifier(AllCharactersBackend()).verify(request("甲乙。", "甲。"))
    assert not one_document.accepted


@pytest.mark.asyncio
async def test_empty_answer_or_evidence_is_rejected() -> None:
    verifier = NLIClaimVerifier(SubstringBackend())
    assert (await verifier.verify(request("。", "证据。"))).reason == "no_claims"
    empty = VerificationInput(query="q", answer="企业须注册。", cited_hits=())
    assert (await verifier.verify(empty)).reason == "no_evidence"


@pytest.mark.asyncio
async def test_thresholds_are_respected() -> None:
    strict = NLIClaimVerifier(SubstringBackend(), thresholds=NLIThresholds(entailment=0.95))
    assert not (await strict.verify(request("企业须注册。", "企业须注册。"))).accepted


@pytest.mark.asyncio
async def test_hybrid_rules_veto_an_nli_accept_on_a_changed_number() -> None:
    class AlwaysEntails:
        name = "toy-always"

        async def score(self, premise: str, hypothesis: str) -> EntailmentScores:
            del premise, hypothesis
            return EntailmentScores(0.99, 0.0, 0.01)

    hybrid = CompositeAnswerVerifier(NLIClaimVerifier(AlwaysEntails()), name="nli+rules")
    result = await hybrid.verify(request("补助金额为100万元。", "补助金额为50万元。"))
    assert not result.accepted
    assert result.reason.startswith("claim_contradicted:")


@pytest.mark.asyncio
async def test_transformers_backend_never_downloads_and_needs_the_optional_dependency() -> None:
    backend = TransformersNLIBackend("/nonexistent/local-model")
    assert backend.local_files_only
    assert backend.name == "local-model"
    with pytest.raises((ImportError, OSError)):
        await backend.score("前提", "假设")
