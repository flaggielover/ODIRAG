"""Pluggable NLI claim verification (research prototype, no production switch).

Pieces:

* :class:`ClaimExtractor` / :class:`SentenceClaimExtractor` - split an answer
  into atomic-ish claims (sentence level; boilerplate preambles dropped).
* :func:`build_premises` - evidence windows: single sentences, runs of
  consecutive sentences (cross-sentence), each whole chunk (cross-paragraph)
  and all cited chunks together (cross-document), bounded in length.
* :class:`NLIClaimVerifier` - a claim is SUPPORTED when some premise entails
  it, CONTRADICTED when some premise contradicts it and none entails it,
  NOT_SUPPORTED otherwise; the answer is accepted only if every claim is
  supported.
* :class:`TransformersNLIBackend` - a local sequence-classification NLI model
  via ``transformers`` (optional dependency, never downloaded at run time:
  ``local_files_only`` by default).

Nothing here is wired into the chat pipeline. It is used by
scripts/eval/verifier_research.py; no model was run in this repository's
environment (model hosts are not reachable from it; see docs/v2/BLOCKERS.md).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import import_module
from time import perf_counter
from typing import Any, Protocol

from app.rag.verification.base import (
    Claim,
    ClaimVerdict,
    ClaimVerdictLabel,
    EntailmentScores,
    NLIBackend,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.rules import split_claims

_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")
_PREAMBLE = re.compile(
    r"^(?:根据(?:检索到的|现有|所提供的|相关)?(?:官方)?(?:文件|资料|证据|政策)[，,:：]?|"
    r"综上所述[，,:：]?|总之[，,:：]?)"
)


class ClaimExtractor(Protocol):
    name: str

    def extract(self, answer: str) -> tuple[Claim, ...]: ...


class SentenceClaimExtractor:
    """Sentence-level claims, reusing the rules-v0 splitter; preambles such as
    a "根据检索到的官方文件" preamble is stripped so it is not verified as a claim."""

    name = "sentence-v1"

    def extract(self, answer: str) -> tuple[Claim, ...]:
        claims: list[Claim] = []
        for claim in split_claims(answer):
            text = _PREAMBLE.sub("", claim.text).strip(" ，,：:")
            if len(text) >= 2:
                claims.append(Claim(len(claims), text))
        return tuple(claims)


def sentences(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in _SENTENCE.findall(text) if part.strip())


def build_premises(
    evidence_texts: Sequence[str],
    *,
    window: int = 2,
    max_chars: int = 1200,
) -> tuple[str, ...]:
    """Distinct premises, most local first. Long texts are cut at
    ``max_chars`` (a model's input limit; the cut is recorded by callers)."""

    ordered: list[str] = []
    for text in evidence_texts:
        parts = sentences(text)
        for size in range(1, max(1, window) + 1):
            for start in range(0, max(0, len(parts) - size + 1)):
                ordered.append("".join(parts[start : start + size]))
        ordered.append(text)
    if len(evidence_texts) > 1:
        ordered.append("\n".join(evidence_texts))
    seen: set[str] = set()
    premises = []
    for premise in ordered:
        clipped = premise[:max_chars]
        if clipped and clipped not in seen:
            seen.add(clipped)
            premises.append(clipped)
    return tuple(premises)


@dataclass(frozen=True, slots=True)
class NLIThresholds:
    entailment: float = 0.5
    contradiction: float = 0.5


class NLIClaimVerifier:
    """Claim-level verifier over any :class:`NLIBackend`."""

    def __init__(
        self,
        backend: NLIBackend,
        *,
        extractor: ClaimExtractor | None = None,
        thresholds: NLIThresholds | None = None,
        window: int = 2,
        max_premise_chars: int = 1200,
        name: str | None = None,
    ) -> None:
        self.backend = backend
        self.extractor = extractor or SentenceClaimExtractor()
        self.thresholds = thresholds or NLIThresholds()
        self.window = window
        self.max_premise_chars = max_premise_chars
        self.name = name or f"nli:{backend.name}"

    async def verify(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        claims = self.extractor.extract(request.answer)
        premises = build_premises(
            request.evidence_texts, window=self.window, max_chars=self.max_premise_chars
        )
        if not claims or not premises:
            return VerificationResult(
                verifier=self.name,
                accepted=False,
                reason="no_claims" if not claims else "no_evidence",
                latency_ms=(perf_counter() - started) * 1000,
            )
        pairs = [(premise, claim.text) for claim in claims for premise in premises]
        scores = await _score_all(self.backend, pairs)
        verdicts = []
        for index, claim in enumerate(claims):
            claim_scores = scores[index * len(premises) : (index + 1) * len(premises)]
            verdicts.append(self._verdict(claim, claim_scores))
        failing = [v for v in verdicts if v.label is not ClaimVerdictLabel.SUPPORTED]
        reason = (
            "all_claims_entailed"
            if not failing
            else f"claim_{failing[0].label.value}:{failing[0].check}"
        )
        return VerificationResult(
            verifier=self.name,
            accepted=not failing,
            reason=reason,
            claim_verdicts=tuple(verdicts),
            latency_ms=(perf_counter() - started) * 1000,
            metadata={
                "extractor": self.extractor.name,
                "premises": len(premises),
                "pairs": len(pairs),
                "thresholds": {
                    "entailment": self.thresholds.entailment,
                    "contradiction": self.thresholds.contradiction,
                },
            },
        )

    def _verdict(self, claim: Claim, scores: Sequence[EntailmentScores]) -> ClaimVerdict:
        best_entail = max(score.entailment for score in scores)
        best_contra = max(score.contradiction for score in scores)
        detail = f"entail={best_entail:.3f},contradict={best_contra:.3f}"
        if best_entail >= self.thresholds.entailment:
            label = ClaimVerdictLabel.SUPPORTED
        elif best_contra >= self.thresholds.contradiction:
            label = ClaimVerdictLabel.CONTRADICTED
        else:
            label = ClaimVerdictLabel.NOT_SUPPORTED
        return ClaimVerdict(claim, label, "nli", detail)


async def _score_all(
    backend: NLIBackend, pairs: Sequence[tuple[str, str]]
) -> list[EntailmentScores]:
    batch = getattr(backend, "score_batch", None)
    if batch is not None:
        return list(await batch(pairs))
    return list(await asyncio.gather(*(backend.score(premise, claim) for premise, claim in pairs)))


def label_indices(id2label: Mapping[int | str, str]) -> dict[str, int]:
    """Map a model's ``id2label`` to entailment/neutral/contradiction indices.

    Accepts the usual spellings (ENTAILMENT, entailment, "not_entailment",
    CONTRADICTION). Two-class models (entailment vs not_entailment) get no
    contradiction index; their "not" class is read as neutral.
    """

    found: dict[str, int] = {}
    for raw_index, raw_label in id2label.items():
        label = str(raw_label).lower().replace("-", "_")
        index = int(raw_index)
        if label.startswith("not_entail") or label in {"non_entailment", "not_entailed"}:
            found["neutral"] = index
        elif label.startswith("entail"):
            found["entailment"] = index
        elif label.startswith("contradict"):
            found["contradiction"] = index
        elif label.startswith("neutral"):
            found["neutral"] = index
    if "entailment" not in found:
        raise ValueError(f"cannot find an entailment label in {dict(id2label)!r}")
    return found


def scores_from_probabilities(
    probabilities: Sequence[float], indices: Mapping[str, int]
) -> EntailmentScores:
    def at(key: str) -> float:
        index = indices.get(key)
        return float(probabilities[index]) if index is not None else 0.0

    return EntailmentScores(at("entailment"), at("neutral"), at("contradiction"))


class TransformersNLIBackend:
    """Local NLI cross-encoder (``AutoModelForSequenceClassification``).

    ``model`` is a local directory (or a cached hub id); with the default
    ``local_files_only=True`` nothing is downloaded. Requires ``torch`` and
    ``transformers``, which are not backend dependencies.
    """

    def __init__(
        self,
        model: str,
        *,
        device: str = "cpu",
        max_length: int = 512,
        batch_size: int = 16,
        local_files_only: bool = True,
    ) -> None:
        self.model_path = model
        self.name = model.rstrip("/").rsplit("/", 1)[-1]
        self.device = device
        self.max_length = max_length
        self.batch_size = batch_size
        self.local_files_only = local_files_only
        self._loaded: tuple[Any, Any, dict[str, int]] | None = None

    def _load(self) -> tuple[Any, Any, dict[str, int]]:
        if self._loaded is None:
            transformers = import_module("transformers")
            tokenizer = transformers.AutoTokenizer.from_pretrained(
                self.model_path, local_files_only=self.local_files_only
            )
            model = transformers.AutoModelForSequenceClassification.from_pretrained(
                self.model_path, local_files_only=self.local_files_only
            )
            model.to(self.device)
            model.eval()
            self._loaded = (tokenizer, model, label_indices(model.config.id2label))
        return self._loaded

    def _score_sync(self, pairs: Sequence[tuple[str, str]]) -> list[EntailmentScores]:
        torch = import_module("torch")
        tokenizer, model, indices = self._load()
        results: list[EntailmentScores] = []
        for start in range(0, len(pairs), self.batch_size):
            chunk = pairs[start : start + self.batch_size]
            encoded = tokenizer(
                [premise for premise, _ in chunk],
                [hypothesis for _, hypothesis in chunk],
                truncation="only_first",
                max_length=self.max_length,
                padding=True,
                return_tensors="pt",
            ).to(self.device)
            with torch.no_grad():
                probabilities = torch.softmax(model(**encoded).logits, dim=-1).tolist()
            results.extend(scores_from_probabilities(row, indices) for row in probabilities)
        return results

    async def score(self, premise: str, hypothesis: str) -> EntailmentScores:
        return (await self.score_batch([(premise, hypothesis)]))[0]

    async def score_batch(self, pairs: Sequence[tuple[str, str]]) -> list[EntailmentScores]:
        return await asyncio.to_thread(self._score_sync, list(pairs))
