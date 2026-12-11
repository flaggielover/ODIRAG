"""Deterministic claim-level verifier (``claims-rules-v1``, research prototype).

Pipeline for one answer:

1. :class:`~app.rag.verification.claims.AtomicClaimExtractor` splits it into
   factual, hedge and meta claims with their citations.
2. Evidence is split into sentences, clauses (after double-negation
   canonicalisation) and *value units* (clauses that carry a number or date,
   with the value-less clauses before them merged in so that a value stays
   bound to its subject: "对首次认定的企业" + "给予30万元").
3. Each factual claim is checked against all cited evidence together
   (cross-sentence and cross-document):

   * coverage      every clause must be lexically covered (content bigrams);
   * values        each number / date is compared with the best-aligned value
                   unit: different value or unit -> contradicted, opposite bound
                   (不超过 vs 不低于) -> contradicted, absent -> not supported;
   * entities      members of closed exclusive sets (首次/重新, 博士/硕士,
                   成都/重庆, 一次性/分三年 ...) absent from the evidence while
                   the evidence names another member -> contradicted;
   * exceptions    a claim about an excluded group must carry the opposite
                   polarity of the general rule;
   * polarity, modality (obligation vs permission) per aligned clause;
   * condition strength (necessary stated, sufficient claimed) and
     over-generalisation (所有 vs 符合条件的) -> not supported;
   * roles         the same duty bound to a different actor -> contradicted.

4. Hedge claims ("文件未明确有效期") are contradicted when the evidence does
   state a definite value for the topic, supported otherwise.
5. Citation binding: a claim that is supported by the evidence set but not by
   the documents it cites is not supported.

The answer is accepted only if every claim is supported. A continuous score
(``metadata["score"]``) supports risk-coverage analysis. This verifier is not
wired into the chat pipeline; it runs offline or in shadow mode only.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from time import perf_counter

from app.rag.verification.base import (
    Claim,
    ClaimVerdict,
    ClaimVerdictLabel,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.claims import HEDGE, AtomicClaim, AtomicClaimExtractor, ClaimKind
from app.rag.verification.semantics import (
    DateMention,
    Quantity,
    canonical_requirements,
    comparators_conflict,
    condition_strength,
    content_bigrams,
    dates,
    exceptions,
    exclusive_entities,
    modality,
    polarity,
    quantities,
    recall,
    restrictive_modifiers,
    role_bindings,
    same_actor,
    same_duty,
    same_value,
    topical,
    universal_quantifier,
)

_SENTENCE = re.compile(r"[^。！？!?；;\n]+")
_PER = re.compile(r"每(?:年|月|季度|期|次|人|户|家|个)")
_DISJUNCTION = re.compile(r"或者|或(?![许是])")
_CONJUNCTION = re.compile(r"且|并且|同时(?:满足|具备|符合)|以及")
# A colon between digits is a ratio (4:3:3), not a clause boundary.
_CLAUSE = re.compile(r"[，,]|(?<!\d)[：:]|[：:](?!\d)")


@dataclass(frozen=True, slots=True)
class Thresholds:
    """All tunable constants; chosen on the development set only."""

    clause_coverage: float = 0.5  # min recall of a clause's content bigrams
    align: float = 0.5  # min recall before polarity / modality are compared
    value_align: float = 0.3  # min recall before a value mismatch is a contradiction
    exception_subject: float = 0.75
    exception_predicate: float = 0.5
    hedge_topic: float = 0.6


@dataclass(frozen=True, slots=True)
class _Unit:
    doc: int
    text: str
    tokens: frozenset[str]
    quantities: tuple[Quantity, ...]
    dates: tuple[DateMention, ...]


@dataclass(frozen=True, slots=True)
class _Evidence:
    docs: tuple[int, ...]
    sentences: tuple[_Unit, ...]
    clauses: tuple[_Unit, ...]
    values: tuple[_Unit, ...]
    tokens: frozenset[str]
    entities: dict[str, frozenset[str]]


def _unit(doc: int, text: str) -> _Unit:
    return _Unit(doc, text, topical(content_bigrams(text)), quantities(text), dates(text))


def _value_units(doc: int, clauses: Sequence[str]) -> list[_Unit]:
    """Merge value-less clauses into the next clause that carries a value."""

    units: list[_Unit] = []
    pending: list[str] = []
    for clause in clauses:
        pending.append(clause)
        if quantities(clause) or dates(clause):
            units.append(_unit(doc, "，".join(pending)))
            pending = []
    if pending and units:
        last = units.pop()
        units.append(_unit(doc, last.text + "，" + "，".join(pending)))
    return units


def _split_clauses(sentence: str) -> list[str]:
    return [part.strip() for part in _CLAUSE.split(sentence) if part.strip()]


def _index_evidence(texts: Sequence[str], docs: Sequence[int]) -> _Evidence:
    sentences: list[_Unit] = []
    clauses: list[_Unit] = []
    values: list[_Unit] = []
    for doc in docs:
        for raw in _SENTENCE.findall(texts[doc]):
            sentence = raw.strip()
            if not sentence:
                continue
            sentences.append(_unit(doc, sentence))
            parts = _split_clauses(canonical_requirements(sentence))
            clauses.extend(_unit(doc, part) for part in parts)
            # Adjacent clause pairs keep a subject clause with its predicate
            # (已享受同类补助的项目 + 不得重复申报).
            clauses.extend(_unit(doc, f"{left}，{right}") for left, right in pairwise(parts))
            values.extend(_value_units(doc, parts))
    joined = "\n".join(texts[doc] for doc in docs)
    tokens: frozenset[str] = frozenset().union(*(unit.tokens for unit in sentences))
    return _Evidence(
        tuple(docs),
        tuple(sentences),
        tuple(clauses),
        tuple(values),
        tokens,
        exclusive_entities(joined),
    )


def _best(tokens: frozenset[str], units: Sequence[_Unit]) -> tuple[float, list[_Unit]]:
    """Highest recall and every unit that reaches it (ties are kept)."""

    best, tied = -1.0, []
    for unit in units:
        score = recall(tokens, unit.tokens)
        if score > best + 1e-9:
            best, tied = score, [unit]
        elif abs(score - best) <= 1e-9:
            tied.append(unit)
    return max(best, 0.0), tied


def _unit_class(quantity: Quantity) -> str:
    return quantity.unit.split(":")[0]


def _quantity_match(claim: Quantity, evidence: Quantity) -> bool:
    if claim.unit.startswith("ratio_tuple"):
        return claim.unit == evidence.unit
    return claim.unit == evidence.unit and same_value(claim.value, evidence.value)


def _derived(claimed: Quantity, evidence: Sequence[Quantity]) -> bool:
    """One-step arithmetic: amount x ratio (总额的50%) or amount / count (分两年)."""

    amounts = [q.value for q in evidence if q.unit == claimed.unit and q.comparator == "="]
    ratios = [q.value for q in evidence if q.unit == "ratio" and q.comparator == "="]
    counts = [
        q.value
        for q in evidence
        if q.unit.startswith("duration") or q.unit in {"installment", "count_times", "batch"}
    ]
    for amount in amounts:
        if any(same_value(amount * ratio, claimed.value) for ratio in ratios):
            return True
        if any(count > 1 and same_value(amount / count, claimed.value) for count in counts):
            return True
    return False


def _confusable_units(left: str, right: str) -> bool:
    return left != right and left.split("_")[0] == right.split("_")[0] == "duration"


@dataclass(frozen=True, slots=True)
class _Finding:
    label: ClaimVerdictLabel
    check: str
    detail: str


class ClaimRulesVerifier:
    """``claims-rules-v1``: atomic claims checked by deterministic rules."""

    def __init__(
        self,
        thresholds: Thresholds | None = None,
        extractor: AtomicClaimExtractor | None = None,
        *,
        name: str = "claims-rules-v1",
    ) -> None:
        self.thresholds = thresholds or Thresholds()
        self.extractor = extractor or AtomicClaimExtractor()
        self.name = name

    async def verify(self, request: VerificationInput) -> VerificationResult:
        return self.verify_sync(request)

    def verify_sync(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        texts = request.evidence_texts
        chunk_ids = [hit.chunk_id for hit in request.cited_hits]
        claims = self.extractor.extract(request.answer, chunk_ids)
        all_docs = _index_evidence(texts, range(len(texts)))
        verdicts: list[ClaimVerdict] = []
        scores: list[float] = []
        for claim in claims:
            verdict, score = self._verify_claim(claim, texts, all_docs)
            verdicts.append(verdict)
            scores.append(score)
        checked = [
            verdict
            for verdict, claim in zip(verdicts, claims, strict=True)
            if claim.kind is not ClaimKind.META
        ]
        contradicted = [v for v in checked if v.label is ClaimVerdictLabel.CONTRADICTED]
        unsupported = [v for v in checked if v.label is ClaimVerdictLabel.NOT_SUPPORTED]
        if not checked:
            accepted, reason = False, "no_checkable_claims"
        elif contradicted:
            accepted, reason = False, f"claim_contradicted:{contradicted[0].check}"
        elif unsupported:
            accepted, reason = False, f"claim_not_supported:{unsupported[0].check}"
        else:
            accepted, reason = True, "all_claims_supported"
        return VerificationResult(
            verifier=self.name,
            accepted=accepted,
            reason=reason,
            claim_verdicts=tuple(verdicts),
            latency_ms=(perf_counter() - started) * 1000,
            metadata={
                "score": round(min(scores), 4) if checked else 0.0,
                "claim_scores": [round(score, 4) for score in scores],
                "claims": len(claims),
                "claim_kinds": [claim.kind.value for claim in claims],
            },
        )

    # ------------------------------------------------------------------ #
    def _verify_claim(
        self, claim: AtomicClaim, texts: Sequence[str], evidence: _Evidence
    ) -> tuple[ClaimVerdict, float]:
        base = Claim(claim.index, claim.text)
        if claim.kind is ClaimKind.META:
            return ClaimVerdict(base, ClaimVerdictLabel.SUPPORTED, "meta", None), 1.0
        if claim.kind is ClaimKind.HEDGE:
            finding = self._hedge(claim, evidence)
            score = 1.0 if finding.label is ClaimVerdictLabel.SUPPORTED else 0.0
            return ClaimVerdict(base, finding.label, finding.check, finding.detail), score
        findings, coverage = self._check(claim, evidence)
        label, check, detail = self._resolve(findings)
        if label is ClaimVerdictLabel.SUPPORTED and claim.citations:
            invalid = [index for index in claim.citations if not 1 <= index <= len(texts)]
            if invalid:
                label, check, detail = (
                    ClaimVerdictLabel.NOT_SUPPORTED,
                    "citation_invalid",
                    f"cited evidence {invalid} does not exist",
                )
            else:
                cited = _index_evidence(texts, [index - 1 for index in claim.citations])
                cited_findings, _ = self._check(claim, cited)
                cited_label, cited_check, _ = self._resolve(cited_findings)
                if cited_label is not ClaimVerdictLabel.SUPPORTED:
                    label, check, detail = (
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "citation_binding",
                        f"supported by the evidence set but not by cited {list(claim.citations)}"
                        f" ({cited_check})",
                    )
        if label is ClaimVerdictLabel.CONTRADICTED:
            score = 0.0
        elif label is ClaimVerdictLabel.NOT_SUPPORTED:
            score = 0.25 * coverage
        else:
            score = 0.5 + 0.5 * coverage
        return ClaimVerdict(base, label, check, detail), score

    @staticmethod
    def _resolve(findings: Sequence[_Finding]) -> tuple[ClaimVerdictLabel, str, str | None]:
        for wanted in (ClaimVerdictLabel.CONTRADICTED, ClaimVerdictLabel.NOT_SUPPORTED):
            for finding in findings:
                if finding.label is wanted:
                    return finding.label, finding.check, finding.detail
        return ClaimVerdictLabel.SUPPORTED, "all_checks_passed", None

    def _check(self, claim: AtomicClaim, evidence: _Evidence) -> tuple[list[_Finding], float]:
        findings: list[_Finding] = []
        coverage = self._coverage(claim, evidence, findings)
        self._values(claim, evidence, findings)
        self._entities(claim, evidence, findings)
        exception_applied = self._exceptions(claim, evidence, findings)
        self._clause_logic(claim, evidence, findings, check_polarity=not exception_applied)
        self._sentence_logic(claim, evidence, findings)
        self._roles(claim, evidence, findings)
        return findings, coverage

    # ------------------------------------------------------------------ #
    def _coverage(self, claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]) -> float:
        lowest = 1.0
        for clause in claim.clauses:
            tokens = topical(content_bigrams(clause))
            if len(tokens) < 2:
                continue
            score = recall(tokens, evidence.tokens)
            lowest = min(lowest, score)
            if score < self.thresholds.clause_coverage:
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "unsupported_content",
                        f"{clause} (coverage {score:.2f})",
                    )
                )
        return lowest

    def _values(self, claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]) -> None:
        all_quantities = [q for unit in evidence.values for q in unit.quantities]
        all_dates = [d for unit in evidence.values for d in unit.dates]
        for unit in _value_units(-1, list(claim.clauses)):
            for quantity in unit.quantities:
                tied = self._align_value(unit, quantity.start, quantity.end, evidence)
                findings.extend(self._quantity(quantity, tied, all_quantities))
            for date in unit.dates:
                tied = self._align_value(unit, date.start, date.end, evidence)
                findings.extend(self._date(date, tied, all_dates))
            self._rate_scope(unit, evidence, findings)

    def _align_value(self, unit: _Unit, start: int, end: int, evidence: _Evidence) -> list[_Unit]:
        """Evidence value units best aligned to the words around one value.

        The context is the part of the value unit between the neighbouring
        values, so a clause with several values aligns each value to its own
        evidence unit. Empty if the alignment is too weak.
        """

        bounds = sorted(
            {(q.start, q.end) for q in unit.quantities} | {(d.start, d.end) for d in unit.dates}
        )
        left = max((stop for begin, stop in bounds if stop <= start), default=0)
        right = min((begin for begin, stop in bounds if begin >= end), default=len(unit.text))
        context = unit.text[left:right]
        tokens = topical(content_bigrams(context)) or unit.tokens
        score, tied = _best(tokens, evidence.values)
        return tied if score >= self.thresholds.value_align else []

    @staticmethod
    def _rate_scope(unit: _Unit, evidence: _Evidence, findings: list[_Finding]) -> None:
        """每年10万元 needs evidence that states 10万元 per year, not 10万元 in total."""

        for quantity in unit.quantities:
            per = _PER.search(unit.text[max(0, quantity.start - 8) : quantity.start])
            if per is None:
                continue
            holders = [
                other
                for other in evidence.values
                if any(_quantity_match(quantity, q) for q in other.quantities)
            ]
            mentioned = any(per.group(0) in other.text for other in evidence.sentences)
            if holders and mentioned and all(per.group(0) not in h.text for h in holders):
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "rate_scope",
                        f"{per.group(0)}{quantity.surface}: evidence states the amount"
                        f" without {per.group(0)}",
                    )
                )

    @staticmethod
    def _quantity(
        claimed: Quantity, tied: Sequence[_Unit], everywhere: Sequence[Quantity]
    ) -> list[_Finding]:
        findings = ClaimRulesVerifier._aligned_quantity(claimed, tied)
        if findings is not None:
            return findings
        anywhere = [q for q in everywhere if _quantity_match(claimed, q)]
        if anywhere:
            if all(comparators_conflict(claimed.comparator, q.comparator) for q in anywhere):
                return [
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "quantity_comparator",
                        f"{claimed.surface} ({claimed.comparator}) vs bound"
                        f" {anywhere[0].comparator} in evidence",
                    )
                ]
            return []
        if _derived(claimed, everywhere):
            return []
        return [
            _Finding(
                ClaimVerdictLabel.NOT_SUPPORTED,
                "quantity_absent",
                f"{claimed.surface} not stated in the evidence",
            )
        ]

    @staticmethod
    def _aligned_quantity(claimed: Quantity, tied: Sequence[_Unit]) -> list[_Finding] | None:
        """Findings against the best-aligned value unit; ``None`` = not decided there."""

        matched = [q for unit in tied for q in unit.quantities if _quantity_match(claimed, q)]
        if matched:
            if all(comparators_conflict(claimed.comparator, q.comparator) for q in matched):
                return [
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "quantity_comparator",
                        f"{claimed.surface} ({claimed.comparator}) vs bound"
                        f" {matched[0].comparator} in evidence",
                    )
                ]
            return []
        same_class = [
            q for unit in tied for q in unit.quantities if _unit_class(q) == _unit_class(claimed)
        ]
        if same_class:
            return [
                _Finding(
                    ClaimVerdictLabel.CONTRADICTED,
                    "quantity_value",
                    f"{claimed.surface} vs {same_class[0].surface}",
                )
            ]
        confusable = [
            q
            for unit in tied
            for q in unit.quantities
            if same_value(q.value, claimed.value) and _confusable_units(q.unit, claimed.unit)
        ]
        if confusable:
            return [
                _Finding(
                    ClaimVerdictLabel.CONTRADICTED,
                    "quantity_unit",
                    f"{claimed.surface} vs {confusable[0].surface}",
                )
            ]
        return None

    @staticmethod
    def _date(
        claimed: DateMention, tied: Sequence[_Unit], everywhere: Sequence[DateMention]
    ) -> list[_Finding]:
        local = [d for unit in tied for d in unit.dates]
        if any(claimed.matches(d) for d in local):
            return []
        if local:
            return [
                _Finding(
                    ClaimVerdictLabel.CONTRADICTED,
                    "date_value",
                    f"{claimed.surface} vs {local[0].surface}",
                )
            ]
        if any(claimed.matches(d) for d in everywhere):
            return []
        return [
            _Finding(
                ClaimVerdictLabel.NOT_SUPPORTED,
                "date_absent",
                f"{claimed.surface} not stated in the evidence",
            )
        ]

    @staticmethod
    def _entities(claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]) -> None:
        for category, members in exclusive_entities(claim.text).items():
            stated = evidence.entities.get(category)
            if not stated:
                continue
            missing = sorted(members - stated)
            if missing:
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        f"entity_{category}",
                        f"{'/'.join(missing)} vs evidence {'/'.join(sorted(stated))}",
                    )
                )

    def _exceptions(
        self, claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]
    ) -> bool:
        claim_tokens = topical(content_bigrams(claim.text))
        for sentence in evidence.sentences:
            for exclusion in exceptions(sentence.text):
                subject = topical(content_bigrams(exclusion.excluded))
                predicate = topical(content_bigrams(exclusion.predicate))
                if not subject or not predicate:
                    continue
                if recall(subject, claim_tokens) < self.thresholds.exception_subject:
                    continue
                if recall(predicate, claim_tokens) < self.thresholds.exception_predicate:
                    continue
                expected = 1 - polarity(exclusion.predicate)
                if polarity(claim.text) != expected:
                    findings.append(
                        _Finding(
                            ClaimVerdictLabel.CONTRADICTED,
                            "exception",
                            f"{exclusion.excluded} is excluded from: {exclusion.predicate}",
                        )
                    )
                return True
        return False

    def _clause_logic(
        self,
        claim: AtomicClaim,
        evidence: _Evidence,
        findings: list[_Finding],
        *,
        check_polarity: bool,
    ) -> None:
        for clause in _split_clauses(canonical_requirements(claim.text)):
            tokens = topical(content_bigrams(clause))
            if len(tokens) < 2:
                continue
            score, tied = _best(tokens, evidence.clauses)
            if score < self.thresholds.align:
                continue
            if check_polarity and all(polarity(clause) != polarity(u.text) for u in tied):
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "polarity",
                        f"{clause} vs {tied[0].text}",
                    )
                )
            claimed = modality(clause)
            stated = [modality(unit.text) for unit in tied]
            if claimed and all(value and value != claimed for value in stated):
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "modality",
                        f"{claimed} claimed, {stated[0]} stated: {tied[0].text}",
                    )
                )

    def _sentence_logic(
        self, claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]
    ) -> None:
        tokens = topical(content_bigrams(claim.text))
        score, tied = _best(tokens, evidence.sentences)
        if not tied or score < self.thresholds.align:
            return
        if condition_strength(claim.text) == "sufficient" and all(
            condition_strength(unit.text) != "sufficient" for unit in tied
        ):
            findings.append(
                _Finding(
                    ClaimVerdictLabel.NOT_SUPPORTED,
                    "condition_strength",
                    f"sufficient condition claimed; evidence: {tied[0].text}",
                )
            )
        claimed = quantities(claim.text)
        for unit in tied:
            if not _CONJUNCTION.search(unit.text):
                continue
            bounded = [q for q in unit.quantities if q.comparator != "="]
            kept = [q for q in bounded if any(_quantity_match(c, q) for c in claimed)]
            dropped = [q for q in bounded if q not in kept]
            if kept and dropped:
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "condition_dropped",
                        f"evidence also requires {dropped[0].surface}: {unit.text}",
                    )
                )
                break
        if _DISJUNCTION.search(claim.text) and all(
            _CONJUNCTION.search(unit.text) and not _DISJUNCTION.search(unit.text) for unit in tied
        ):
            findings.append(
                _Finding(
                    ClaimVerdictLabel.NOT_SUPPORTED,
                    "condition_conjunction",
                    f"evidence requires all conditions: {tied[0].text}",
                )
            )
        if universal_quantifier(claim.text):
            claimed_bounds = {q.comparator for q in quantities(claim.text)}
            restrictions = [
                modifier
                for unit in tied
                for modifier in restrictive_modifiers(unit.text)
                if modifier not in claim.text
            ] + [
                q.surface
                for unit in tied
                for q in unit.quantities
                if q.comparator in {"<=", "<"} and q.comparator not in claimed_bounds
            ]
            if restrictions:
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "over_generalization",
                        f"evidence restricts to {restrictions[0]}",
                    )
                )

    @staticmethod
    def _roles(claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]) -> None:
        stated = [
            binding for sentence in evidence.sentences for binding in role_bindings(sentence.text)
        ]
        for binding in role_bindings(claim.text):
            duty = [other for other in stated if same_duty(other.duty, binding.duty)]
            if duty and not any(same_actor(binding.actor, other.actor) for other in duty):
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "role_binding",
                        f"{binding.actor} {binding.duty} vs {duty[0].actor}",
                    )
                )

    def _hedge(self, claim: AtomicClaim, evidence: _Evidence) -> _Finding:
        topic = HEDGE.sub(" ", claim.text)
        topic = re.sub(
            r"^(?:但是|但|不过|而|且|并且)|是否|具体|相关|有关|文件|原文|材料|证据|政策|其中|中",
            " ",
            topic,
        )
        tokens = topical(content_bigrams(topic))
        if not tokens:
            return _Finding(ClaimVerdictLabel.SUPPORTED, "hedge_generic", "no topic words")
        score, tied = _best(tokens, evidence.sentences)
        definite = [
            unit for unit in tied if unit.quantities or unit.dates or role_bindings(unit.text)
        ]
        if score >= self.thresholds.hedge_topic and definite:
            return _Finding(
                ClaimVerdictLabel.CONTRADICTED,
                "unwarranted_hedge",
                f"evidence states it: {definite[0].text}",
            )
        return _Finding(
            ClaimVerdictLabel.SUPPORTED,
            "warranted_hedge",
            f"topic coverage {score:.2f}",
        )
