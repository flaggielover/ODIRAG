"""Deterministic claim-level verifier (``claims-rules-v2``, research prototype).

``claims-rules-v1`` (commit ca78946) and ``v1.1`` (906e7ad) are frozen; their
results stay in docs/research/phase3/results/verifier_layers_v1.json. v2 is
the review-hardening release (V7-01, V7-02); its changes are marked "v2".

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
                   unit through :func:`quantity_relation` / :func:`date_relation`
                   (v2): exact, cap, floor and range are sets of admissible
                   values; no overlap -> contradicted, an exact value claimed
                   for a stated bound or a date more precise than the evidence
                   -> not supported, absent -> not supported;
   * entities      members of closed exclusive sets (首次/重新, 博士/硕士,
                   成都/重庆, 一次性/分三年 ...) absent from the evidence while
                   the evidence names another member -> contradicted;
   * exceptions    a claim about an excluded group must carry the opposite
                   polarity of the general rule; a universal claim (所有企业)
                   over a rule with an exclusion is contradicted (v2);
   * polarity, modality (obligation vs permission) per aligned clause;
   * condition strength (necessary stated, sufficient claimed, and v2: necessary
     claimed, not stated), a dropped conjoined condition (v2), a dropped
     qualifier such as 原则上 (v2), a total negation claimed for a partial one
     (v2) and over-generalisation (所有 vs 符合条件的) -> not supported;
   * roles         the same duty bound to a different actor -> contradicted;
   * relations     agent and recipient swapped (企业向财政部门报送 vs
                   财政部门向企业报送) -> contradicted (v2).

4. Hedge claims ("文件未明确有效期") are contradicted when the evidence does
   state a definite value for the topic, supported otherwise.
5. Citation integrity (v2) is decided separately from the rules and can only
   lower a verdict: a citation that names no evidence (index out of range,
   unknown UUID) -> ``citation_invalid``; a cited claim that its own cited
   documents do not support -> ``citation_binding``; a contradiction found in
   the cited documents is kept. ``metadata["citation_status"]`` records the
   status per claim (uncited / bound / invalid / unbound) and
   ``metadata["claim_citations"]`` the indices, so a second stage can be
   given only the cited evidence.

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
    condition_conjuncts,
    condition_strength,
    content_bigrams,
    date_relation,
    dates,
    directed_relations,
    exceptions,
    exclusive_entities,
    modality,
    negation_scope,
    normalise_numbers,
    polarity,
    qualifiers,
    quantities,
    quantity_relation,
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
    conjunct_kept: float = 0.6  # a condition counts as kept above this recall (v2)
    conjunct_dropped: float = 0.34  # and as dropped below this one (v2)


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


def _bound_finding(claimed: Quantity, stated: Quantity) -> _Finding:
    return _Finding(
        ClaimVerdictLabel.NOT_SUPPORTED,
        "quantity_bound",
        f"{claimed.surface} ({claimed.comparator}) not implied by {stated.surface}"
        f" ({stated.comparator})",
    )


@dataclass(frozen=True, slots=True)
class _Finding:
    label: ClaimVerdictLabel
    check: str
    detail: str


ALGORITHM_ID = "claims-rules-v2"


class CitationStatus:
    UNCITED = "uncited"
    BOUND = "bound"
    INVALID = "invalid"
    UNBOUND = "unbound"


class ClaimRulesVerifier:
    """``claims-rules-v2``: atomic claims checked by deterministic rules."""

    def __init__(
        self,
        thresholds: Thresholds | None = None,
        extractor: AtomicClaimExtractor | None = None,
        *,
        name: str = ALGORITHM_ID,
    ) -> None:
        self.thresholds = thresholds or Thresholds()
        self.extractor = extractor or AtomicClaimExtractor()
        self.name = name

    async def verify(self, request: VerificationInput) -> VerificationResult:
        return self.verify_sync(request)

    def verify_sync(self, request: VerificationInput) -> VerificationResult:
        started = perf_counter()
        texts = tuple(normalise_numbers(text) for text in request.evidence_texts)
        chunk_ids = [hit.chunk_id for hit in request.cited_hits]
        claims = self.extractor.extract(request.answer, chunk_ids)
        all_docs = _index_evidence(texts, range(len(texts)))
        verdicts: list[ClaimVerdict] = []
        scores: list[float] = []
        statuses: list[str] = []
        all_findings: list[list[str]] = []
        for claim in claims:
            verdict, score, status, checks = self._verify_claim(claim, texts, all_docs)
            verdicts.append(verdict)
            scores.append(score)
            statuses.append(status)
            all_findings.append(checks)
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
                "claim_citations": [list(claim.citations) for claim in claims],
                "citation_status": statuses,
                # Every failed check per claim, not only the reported one (v2).
                "claim_findings": all_findings,
            },
        )

    # ------------------------------------------------------------------ #
    def _verify_claim(
        self, claim: AtomicClaim, texts: Sequence[str], evidence: _Evidence
    ) -> tuple[ClaimVerdict, float, str, list[str]]:
        base = Claim(claim.index, claim.text)
        if claim.kind is ClaimKind.META:
            verdict = ClaimVerdict(base, ClaimVerdictLabel.SUPPORTED, "meta", None)
            return verdict, 1.0, CitationStatus.UNCITED, []
        if claim.kind is ClaimKind.HEDGE:
            finding = self._hedge(claim, evidence)
            score = 1.0 if finding.label is ClaimVerdictLabel.SUPPORTED else 0.0
            failed = [] if finding.label is ClaimVerdictLabel.SUPPORTED else [finding.check]
            return (
                ClaimVerdict(base, finding.label, finding.check, finding.detail),
                score,
                CitationStatus.UNCITED,
                failed,
            )
        findings, coverage = self._check(claim, evidence)
        label, check, detail = self._resolve(findings)
        status, citation = self._citation(claim, texts, label)
        # Citation integrity can only lower the verdict; a rule CONTRADICTED stays.
        # A citation failure is reported in preference to a rule NOT_SUPPORTED.
        if citation is not None and label is not ClaimVerdictLabel.CONTRADICTED:
            rule = f"{check}: {detail}" if label is ClaimVerdictLabel.NOT_SUPPORTED else None
            label, check = citation.label, citation.check
            detail = citation.detail if rule is None else f"{citation.detail}; rule {rule}"
        if label is ClaimVerdictLabel.CONTRADICTED:
            score = 0.0
        elif label is ClaimVerdictLabel.NOT_SUPPORTED:
            score = 0.25 * coverage
        else:
            score = 0.5 + 0.5 * coverage
        checks = [finding.check for finding in findings]
        if citation is not None:
            checks.append(citation.check)
        return ClaimVerdict(base, label, check, detail), score, status, list(dict.fromkeys(checks))

    def _citation(
        self, claim: AtomicClaim, texts: Sequence[str], rule_label: ClaimVerdictLabel
    ) -> tuple[str, _Finding | None]:
        """Citation status and the finding it implies, independent of the rule verdict.

        ``unbound``: the cited documents contradict the claim, or the evidence
        set supports it while its cited documents do not. When the rules cannot
        support the claim on any evidence, the citation itself is not at fault:
        the status stays ``bound`` and a second stage judges the claim against
        the cited documents only.
        """

        out_of_range = [index for index in claim.citations if not 1 <= index <= len(texts)]
        if out_of_range or claim.invalid_citations:
            named = [str(index) for index in out_of_range] + list(claim.invalid_citations)
            return CitationStatus.INVALID, _Finding(
                ClaimVerdictLabel.NOT_SUPPORTED,
                "citation_invalid",
                f"cited evidence {named} does not exist",
            )
        if not claim.citations:
            return CitationStatus.UNCITED, None
        cited = _index_evidence(texts, [index - 1 for index in claim.citations])
        cited_findings, _ = self._check(claim, cited)
        cited_label, cited_check, cited_detail = self._resolve(cited_findings)
        if cited_label is ClaimVerdictLabel.SUPPORTED:
            return CitationStatus.BOUND, None
        if cited_label is ClaimVerdictLabel.CONTRADICTED:
            return CitationStatus.UNBOUND, _Finding(
                cited_label, f"citation_binding:{cited_check}", cited_detail or ""
            )
        if rule_label is not ClaimVerdictLabel.SUPPORTED:
            return CitationStatus.BOUND, None
        return CitationStatus.UNBOUND, _Finding(
            ClaimVerdictLabel.NOT_SUPPORTED,
            "citation_binding",
            f"not supported by its cited evidence {list(claim.citations)} ({cited_check})",
        )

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
        self._relations(claim, evidence, findings)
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
        same_unit = [q for q in everywhere if q.unit == claimed.unit]
        relations = [(quantity_relation(claimed, q), q) for q in same_unit]
        if any(relation == "entails" for relation, _ in relations):
            return []
        same_value_unknown = [
            q
            for relation, q in relations
            if relation == "unknown" and same_value(q.value, claimed.value)
        ]
        if same_value_unknown:
            return [_bound_finding(claimed, same_value_unknown[0])]
        conflicting = [
            q
            for relation, q in relations
            if relation == "contradicts" and same_value(q.value, claimed.value)
        ]
        if conflicting:
            return [
                _Finding(
                    ClaimVerdictLabel.CONTRADICTED,
                    "quantity_comparator",
                    f"{claimed.surface} ({claimed.comparator}) vs bound"
                    f" {conflicting[0].comparator} in evidence",
                )
            ]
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
        """Findings against the best-aligned value unit; ``None`` = not decided there.

        v2: values are compared with :func:`quantity_relation`. Any stated value
        that entails the claim decides SUPPORTED; else an undecidable one (an
        exact value claimed for a stated bound) decides NOT_SUPPORTED; else a
        conflicting value of the same unit decides CONTRADICTED.
        """

        same_unit = [q for unit in tied for q in unit.quantities if q.unit == claimed.unit]
        relations = [(quantity_relation(claimed, q), q) for q in same_unit]
        if any(relation == "entails" for relation, _ in relations):
            return []
        unknown = [q for relation, q in relations if relation == "unknown"]
        if unknown:
            return [_bound_finding(claimed, unknown[0])]
        if relations:
            other = relations[0][1]
            if same_value(other.value, claimed.value) and comparators_conflict(
                claimed.comparator, other.comparator
            ):
                return [
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "quantity_comparator",
                        f"{claimed.surface} ({claimed.comparator}) vs bound"
                        f" {other.comparator} in evidence",
                    )
                ]
            return [
                _Finding(
                    ClaimVerdictLabel.CONTRADICTED,
                    "quantity_value",
                    f"{claimed.surface} ({claimed.comparator}) vs {other.surface}"
                    f" ({other.comparator})",
                )
            ]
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
        """v2: directional. A claim may be less precise than the evidence, never more."""

        for pool, final in (([d for unit in tied for d in unit.dates], True), (everywhere, False)):
            relations = [(date_relation(claimed, d), d) for d in pool]
            if any(relation == "entails" for relation, _ in relations):
                return []
            vaguer = [d for relation, d in relations if relation == "unknown"]
            if vaguer and (final or not any(r == "contradicts" for r, _ in relations)):
                return [
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "date_precision",
                        f"{claimed.surface} is more precise than the evidence {vaguer[0].surface}",
                    )
                ]
            if final and relations:
                return [
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "date_value",
                        f"{claimed.surface} vs {relations[0][1].surface}",
                    )
                ]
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
        universal = universal_quantifier(claim.text)
        previous: _Unit | None = None
        for sentence in evidence.sentences:
            earlier = previous if previous is not None and previous.doc == sentence.doc else None
            previous = sentence
            for exclusion in exceptions(sentence.text):
                rule = exclusion.predicate or (earlier.text if earlier else "")
                # 企业可享受减免。本办法不适用于小微企业。: the rule is the previous sentence.
                subject = topical(content_bigrams(exclusion.excluded))
                predicate = topical(content_bigrams(rule))
                if not subject or not predicate:
                    continue
                head = exclusion.excluded[-2:]
                if (
                    universal
                    and head in claim.text
                    and exclusion.excluded not in claim.text
                    and recall(predicate - subject, claim_tokens)
                    >= self.thresholds.exception_predicate
                    and polarity(claim.text) == polarity(rule)
                ):
                    # 所有企业均可享受减免 vs 企业可享受减免 + 小微企业不适用 (v2).
                    findings.append(
                        _Finding(
                            ClaimVerdictLabel.CONTRADICTED,
                            "exception_ignored",
                            f"evidence excludes {exclusion.excluded} from: {rule}",
                        )
                    )
                    return True
                if recall(subject, claim_tokens) < self.thresholds.exception_subject:
                    continue
                if recall(predicate, claim_tokens) < self.thresholds.exception_predicate:
                    continue
                expected = 1 - polarity(rule)
                if polarity(claim.text) != expected:
                    findings.append(
                        _Finding(
                            ClaimVerdictLabel.CONTRADICTED,
                            "exception",
                            f"{exclusion.excluded} is excluded from: {rule}",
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
            scope = negation_scope(clause)
            if scope == "total" and all(negation_scope(unit.text) == "partial" for unit in tied):
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "negation_scope",
                        f"total negation claimed, partial stated: {tied[0].text}",
                    )
                )
            dropped = [
                word
                for unit in tied
                for word in qualifiers(unit.text)
                if word not in clause and not qualifiers(clause)
            ]
            if dropped and all(qualifiers(unit.text) for unit in tied):
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.NOT_SUPPORTED,
                        "qualifier_dropped",
                        f"evidence qualifies it with {dropped[0]}: {tied[0].text}",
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
        if condition_strength(claim.text) == "necessary" and all(
            condition_strength(unit.text) != "necessary" and modality(unit.text) != "obligation"
            for unit in tied
        ):
            findings.append(
                _Finding(
                    ClaimVerdictLabel.NOT_SUPPORTED,
                    "condition_necessity",
                    f"necessary condition claimed; evidence: {tied[0].text}",
                )
            )
        self._conjuncts(claim, tied, findings)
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

    def _conjuncts(
        self, claim: AtomicClaim, tied: Sequence[_Unit], findings: list[_Finding]
    ) -> None:
        """A conjoined condition kept only in part (缴纳社保且完成登记 -> 缴纳社保), v2.

        Dropping a conjunct of a *condition* weakens the antecedent, so the
        claim says more than the evidence. Dropping a conjunct of the
        predicate (应当申报并提交材料 -> 应当申报) is entailed and is not
        flagged: only restrictive and conditional clauses are read.
        """

        claim_tokens = topical(content_bigrams(claim.text))
        for unit in tied:
            for parts in condition_conjuncts(unit.text):
                scores = [
                    recall(topical(content_bigrams(part)), claim_tokens)
                    for part in parts
                    if topical(content_bigrams(part))
                ]
                if len(scores) < 2:
                    continue
                kept = [score >= self.thresholds.conjunct_kept for score in scores]
                lost = [
                    part
                    for part, score in zip(parts, scores, strict=False)
                    if score < self.thresholds.conjunct_dropped
                ]
                if any(kept) and lost:
                    findings.append(
                        _Finding(
                            ClaimVerdictLabel.NOT_SUPPORTED,
                            "condition_dropped",
                            f"evidence also requires {lost[0]}: {unit.text}",
                        )
                    )
                    return

    @staticmethod
    def _relations(claim: AtomicClaim, evidence: _Evidence, findings: list[_Finding]) -> None:
        """Agent and recipient of a transfer (报送 / 拨付 / 提交 ...) swapped, v2."""

        stated = [
            relation
            for sentence in evidence.sentences
            for relation in directed_relations(sentence.text)
        ]
        for relation in directed_relations(claim.text):
            same_verb = [other for other in stated if other.verb == relation.verb]
            forward = [
                other
                for other in same_verb
                if same_actor(other.agent, relation.agent)
                and same_actor(other.recipient, relation.recipient)
            ]
            reverse = [
                other
                for other in same_verb
                if same_actor(other.agent, relation.recipient)
                and same_actor(other.recipient, relation.agent)
            ]
            if reverse and not forward:
                findings.append(
                    _Finding(
                        ClaimVerdictLabel.CONTRADICTED,
                        "relation_direction",
                        f"{relation.agent} {relation.verb} -> {relation.recipient} vs"
                        f" {reverse[0].agent} -> {reverse[0].recipient}",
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
