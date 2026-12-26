"""Layered verifier experiment (Phase 3): each verification layer measured on its own.

Results v2 (``verifier_layers_v2``, review V7-05/V7-06). The v1 results file
(results/verifier_layers_v1.json, claims-rules-v1 rules at ca78946, script at
b60c092) is frozen and read only to compare per item; it is hash-checked.

Layers / strategies
  gate                  production query-coverage gate (EvidenceSufficiencyGate.assess),
                        answer-independent: measured per passage, not per answer
  lexical               production answer validator (gate + lexical claim checks)
  lexical+rules-v0      Phase 1 composite (lexical + targeted rule checks); includes the gate
  claims-rules-v2       atomic claims + deterministic semantic rules, WITHOUT the gate
  gate+claims-rules-v2  the production-shaped pipeline (both must accept)
  nli / llm / hybrid    reported as not run: no local model, no endpoint, no paid API

Comparisons (each item-level McNemar + passage cluster bootstrap + passage sign-flip)
  same_gate             gate+claims-rules-v2 vs lexical+rules-v0: both pass the gate
  verifier_only_vs_v1   claims-rules-v2 vs claims-rules-v1 (frozen per-item outcomes)
  same_gate_vs_v1       gate+claims-rules-v2 vs gate+claims-rules-v1 (frozen)
  gate_asymmetric       claims-rules-v2 (no gate) vs lexical+rules-v0 (gate): the shape of
                        the v1 headline comparison, kept only to show how much of it was
                        the gate; not a like-for-like comparison

Sets (all synthetic or rule-generated; none is independent human-labelled data).
Every input is hash-pinned and verified on entry.
  dev_v2                  development (the v1 rules were designed on it)
  phenomena_v1            development
  review_counterexamples  development: public review counterexamples and structural
                          variants, written together with the v2 fixes
  real_perturb            development stress: rule-generated perturbations of a pinned
                          candidate corpus (labels by construction)
  heldout_v2  (--include-exposed)  EXPOSED: read once for the v1 report, so it is no
                          longer an independent holdout for any later version
  heldout_v0  (--include-exposed)  historical regression set, also read for v1

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/verifier_layers.py \
      [--corpus path/to/documents.jsonl|texts.jsonl] [--include-exposed] [--json out]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import random
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from app.evaluation.paired_tests import passage_differences, sign_flip_test
from app.evaluation.risk_coverage import METRIC_ID, risk_coverage, row_order_aurc
from app.evaluation.statistics import (
    cluster_bootstrap_ci,
    cohen_h,
    mcnemar_exact,
    wilson_interval,
)
from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    AnswerVerifier,
    CompositeAnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
    VerificationResult,
)
from app.rag.verification.claim_verifier import ALGORITHM_ID, ClaimRulesVerifier
from app.rag.verification.semantics import dates, quantities
from app.retrieval.models import RetrievalHit

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data/evaluation/v2"
SETS = {
    "dev_v2": (
        DATA / "verifier_claims_dev_v2.jsonl",
        "194646215dd42f02d960a22ea17a4b27527fa4e9fc8f6eecb9ce14828d9b48bd",
    ),
    "phenomena_v1": (
        DATA / "verifier_phenomena_dev_v1.jsonl",
        "f6b699c9dcccd2b3425c27ad62bc074cb3ce3814ee647d5b9595fa875769954e",
    ),
    "review_counterexamples": (
        DATA / "verifier_review_counterexamples_dev_v1.jsonl",
        "0f21fd87b01182a0930be071cd2012bcdbcebdc372da8416370ed624f91d2e8d",
    ),
}
EXPOSED = {
    "heldout_v2": (
        DATA / "verifier_claims_heldout_v2.jsonl",
        "6d56d53866b7a6652104b7affd298434d78d31c2643796b73493a9549df60468",
    ),
    "heldout_v0": (
        DATA / "verifier_challenge_v0.jsonl",
        "fa8e3b04184e28d6f0fb6705bdc6097019c0105817d2d2b06b0dc5b8d49227a2",
    ),
}
ROLES = {
    "dev_v2": "development (the v1 rules were designed on it)",
    "phenomena_v1": "development",
    "review_counterexamples": "development (review counterexamples and variants, written "
    "with the v2 fixes; optimistic by construction)",
    "heldout_v2": "exposed: read once for the v1 report; not an independent holdout",
    "heldout_v0": "historical regression set (read for the v1 report; not independent)",
    "real_perturb": "development stress (rule-generated labels)",
}
# Corpus inputs accepted for real_perturb, by sha256 of the file.
KNOWN_CORPORA = {
    "8f6abd75a38f6aa3644295286c80081bf0d0605f4ba42c84aa1adcc774775344": "candidate corpus "
    "1.0.0 documents.jsonl (benchmark branch commit 1e341cc; the v1 input; withdrawn from "
    "the branch head, B6-01)",
    "f363045bb4ac1bd08f859a06e744b069382c10fe33cac27b5cc50e3fa5ee0c08": "candidate corpus "
    "1.1.0 texts.jsonl (external, pinned in candidate_corpus_v1/manifest.json)",
}
V1_RESULTS = (
    REPO / "docs/research/phase3/results/verifier_layers_v1.json",
    "f0096f46a6b8a1fe38bd5b84b64ca6aad7027e311ab8c3ade9c77e84a3e77c2a",
)
PERTURB_SEED = 20261211
BASELINE, CANDIDATE = "lexical+rules-v0", ALGORITHM_ID
HISTORICAL = "claims-rules-v1"  # frozen; per-item outcomes come from V1_RESULTS


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
def _load(path: Path, pinned: str | None) -> tuple[list[dict[str, Any]], str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if pinned is not None and digest != pinned:
        raise SystemExit(f"{path}: sha256 {digest} does not match the pinned input {pinned}")
    items = []
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        evidence = item["evidence"]
        if isinstance(evidence, str):  # v0 schema
            evidence = [{"title": item["title"], "content": evidence}]
        item["evidence_list"] = evidence
        item["supported"] = item["label"] in {"supported", "faithful"}
        item.setdefault("category", item.get("mutation", "unknown"))
        item.setdefault("variant", item.get("mutation", "unknown"))
        items.append(item)
    return items, digest


_SENT = re.compile(r"[^。！？；\n]+[。！？；]?")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.findall(text) if 12 <= len(s.strip()) <= 160]


def _item(
    doc: dict[str, Any], variant: str, answer: str, label: str, evidence: Any
) -> dict[str, Any]:
    return {
        "item_id": f"rp-{doc['document_id'][:8]}-{variant}",
        "passage_id": doc["document_id"],
        "category": variant,
        "variant": variant,
        "query": answer[:30],
        "answer": answer,
        "label": label,
        "supported": label == "supported",
        "evidence_list": evidence,
    }


def real_perturbations(corpus: Path) -> tuple[list[dict[str, Any]], str]:
    """Deterministic, label-by-construction perturbations of real excerpts.

    extractive  a sentence copied verbatim                        -> supported
    value       one Arabic-numeral quantity changed (x2 or +1)   -> contradicted
    date        one day / month changed                          -> contradicted
    negation    the first 不得 replaced by 可以                    -> contradicted
    other_doc   the extractive answer against another document   -> not_supported
    The query is the first 30 characters of the answer, so the gate layer is not
    meaningful on this set and is not reported for it.
    """

    raw = corpus.read_bytes()
    docs = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
    rng = random.Random(PERTURB_SEED)
    items: list[dict[str, Any]] = []
    for position, doc in enumerate(docs):
        text = doc["text"]
        evidence = [{"title": doc.get("title", ""), "content": text}]
        sentences = _sentences(text)
        if not sentences:
            continue
        with_value = [s for s in sentences if quantities(s) or dates(s)]
        base = rng.choice(with_value or sentences)
        items.append(_item(doc, "extractive", base, "supported", evidence))
        other = docs[(position + 1 + rng.randrange(len(docs) - 1)) % len(docs)]
        if base.rstrip("。！？；") not in other["text"]:  # boilerplate shared by both is true
            items.append(
                _item(
                    doc,
                    "other_doc",
                    base,
                    "not_supported",
                    [{"title": other.get("title", ""), "content": other["text"]}],
                )
            )
        for sentence in with_value:
            arabic = [q for q in quantities(sentence) if re.fullmatch(r"[\d.]+", q.surface[:1])]
            if arabic:
                quantity = arabic[0]
                number = re.match(r"\d+(?:\.\d+)?", quantity.surface)
                if number:
                    value = float(number.group(0))
                    changed = f"{value * 2:g}" if value >= 2 else f"{value + 1:g}"
                    surface = changed + quantity.surface[number.end() :]
                    answer = sentence[: quantity.start] + surface + sentence[quantity.end :]
                    if surface not in text:
                        items.append(_item(doc, "value", answer, "contradicted", evidence))
                        break
        for sentence in with_value:
            found = [d for d in dates(sentence) if d.day is not None and d.day <= 27]
            if found:
                date = found[0]
                surface = re.sub(
                    r"(\d{1,2})(日?)$", lambda m: f"{int(m.group(1)) + 1}{m.group(2)}", date.surface
                )
                answer = sentence[: date.start] + surface + sentence[date.end :]
                if surface != date.surface and surface not in text:
                    items.append(_item(doc, "date", answer, "contradicted", evidence))
                    break
        for sentence in sentences:
            if "不得" in sentence:
                answer = sentence.replace("不得", "可以", 1)
                items.append(_item(doc, "negation", answer, "contradicted", evidence))
                break
    return items, hashlib.sha256(raw).hexdigest()


def _request(item: dict[str, Any]) -> VerificationInput:
    hits = tuple(
        RetrievalHit(
            f"{item['item_id']}-e{index}",
            f"{item['passage_id']}-d{index}",
            doc["content"],
            doc["title"],
            "https://example.gov/synthetic",
            1.0,
        )
        for index, doc in enumerate(item["evidence_list"])
    )
    return VerificationInput(query=item["query"], answer=item["answer"], cited_hits=hits)


# --------------------------------------------------------------------------- #
# Strategies
# --------------------------------------------------------------------------- #
class GatedVerifier:
    """Production-shaped pipeline: the query gate, then a claim verifier."""

    def __init__(self, gate: EvidenceSufficiencyGate, inner: AnswerVerifier) -> None:
        self.gate = gate
        self.inner = inner
        self.name = f"gate+{inner.name}"

    async def verify(self, request: VerificationInput) -> VerificationResult:
        decision = self.gate.assess(request.query, request.cited_hits)
        inner = await self.inner.verify(request)
        if not decision.sufficient:
            return VerificationResult(
                self.name,
                False,
                f"gate:{decision.reason}",
                inner.claim_verdicts,
                latency_ms=inner.latency_ms,
                metadata=dict(inner.metadata),
            )
        return VerificationResult(
            self.name,
            inner.accepted,
            inner.reason,
            inner.claim_verdicts,
            latency_ms=inner.latency_ms,
            metadata=dict(inner.metadata),
        )


def strategies() -> dict[str, AnswerVerifier]:
    gate = EvidenceSufficiencyGate()
    lexical = LexicalAnswerVerifier(gate)
    claims = ClaimRulesVerifier()
    return {
        "lexical": lexical,
        BASELINE: CompositeAnswerVerifier(lexical),
        CANDIDATE: claims,
        f"gate+{CANDIDATE}": GatedVerifier(gate, claims),
    }


NOT_RUN = {
    "nli": "no local NLI model, torch or GPU in this environment; model hosts are blocked",
    "llm-judge-v2": "no LLM endpoint configured for research; paid APIs not approved",
    f"hybrid-v2({CANDIDATE}->nli|llm)": "needs a judge backend; without one it equals "
    f"{CANDIDATE} by construction",
}


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #
def _rate(numerator: int, denominator: int) -> dict[str, Any] | None:
    if denominator == 0:
        return None
    low, high = wilson_interval(numerator, denominator)
    return {
        "value": round(numerator / denominator, 4),
        "k": numerator,
        "n": denominator,
        "wilson95": [round(low, 4), round(high, 4)],
    }


def _summary(rows: list[tuple[bool, bool]]) -> dict[str, Any]:
    fa = sum(1 for accepted, gold in rows if accepted and not gold)
    fr = sum(1 for accepted, gold in rows if not accepted and gold)
    unsupported = sum(1 for _, gold in rows if not gold)
    supported = len(rows) - unsupported
    far = fa / unsupported if unsupported else None
    frr = fr / supported if supported else None
    balanced = round(1 - (far + frr) / 2, 4) if far is not None and frr is not None else None
    return {
        "n": len(rows),
        "false_accept_rate": _rate(fa, unsupported),
        "false_reject_rate": _rate(fr, supported),
        "balanced_accuracy": balanced,
    }


async def _run(verifier: AnswerVerifier, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    outcomes = []
    for item in items:
        result = await verifier.verify(_request(item))
        outcomes.append(
            {
                "item_id": item["item_id"],
                "accepted": result.accepted,
                "reason": result.reason,
                "score": result.metadata.get("score", 1.0 if result.accepted else 0.0),
                "latency_ms": round(result.latency_ms, 3),
            }
        )
    return outcomes


def _gate_layer(items: list[dict[str, Any]]) -> dict[str, Any]:
    gate = EvidenceSufficiencyGate()
    by_passage: dict[str, dict[str, Any]] = {}
    for item in items:
        if item["passage_id"] in by_passage:
            continue
        decision = gate.assess(item["query"], _request(item).cited_hits)
        by_passage[item["passage_id"]] = {
            "passes": decision.sufficient,
            "reason": decision.reason,
        }
    passed = sum(1 for row in by_passage.values() if row["passes"])
    reasons: dict[str, int] = defaultdict(int)
    for row in by_passage.values():
        if not row["passes"]:
            reasons[row["reason"]] += 1
    return {
        "passages": len(by_passage),
        "pass_rate": _rate(passed, len(by_passage)),
        "reject_reasons": dict(sorted(reasons.items())),
        "note": "answer-independent: a rejected passage rejects every answer variant, "
        "faithful ones included",
    }


def _compare(
    items: list[dict[str, Any]],
    base: list[dict[str, Any]],
    cand: list[dict[str, Any]],
    names: tuple[str, str],
) -> dict[str, Any]:
    correct_a = [o["accepted"] == i["supported"] for i, o in zip(items, base, strict=True)]
    correct_b = [o["accepted"] == i["supported"] for i, o in zip(items, cand, strict=True)]
    only_a = sum(1 for a, b in zip(correct_a, correct_b, strict=True) if a and not b)
    only_b = sum(1 for a, b in zip(correct_a, correct_b, strict=True) if b and not a)
    clusters = [item["passage_id"] for item in items]
    accuracy = cluster_bootstrap_ci(
        [float(x) for x in correct_a], [float(x) for x in correct_b], clusters
    )
    unsupported = [i for i, item in enumerate(items) if not item["supported"]]
    supported = [i for i, item in enumerate(items) if item["supported"]]

    def share(outcomes: list[dict[str, Any]], indices: list[int]) -> float:
        return sum(outcomes[i]["accepted"] for i in indices) / len(indices) if indices else 0.0

    sign_flip = sign_flip_test(passage_differences(correct_a, correct_b, clusters))
    return {
        "baseline": names[0],
        "candidate": names[1],
        "item_level": {
            "correct_baseline": sum(correct_a),
            "correct_candidate": sum(correct_b),
            "n": len(items),
            "correct_only_baseline": only_a,
            "correct_only_candidate": only_b,
            "mcnemar_exact_p": round(mcnemar_exact(only_a, only_b), 6),
        },
        "passage_level": {
            "accuracy_difference_cluster_bootstrap95": {
                key: round(value, 4) if isinstance(value, float) else value
                for key, value in accuracy.items()
            },
            "sign_flip": {
                key: (round(value, 8) if isinstance(value, float) else value)
                for key, value in sign_flip.items()
            },
        },
        "cohen_h_false_accept": (
            round(cohen_h(share(base, unsupported), share(cand, unsupported)), 4)
            if unsupported
            else None
        ),
        "cohen_h_false_reject": (
            round(cohen_h(1 - share(base, supported), 1 - share(cand, supported)), 4)
            if supported
            else None
        ),
    }


def _historical(
    name: str, items: list[dict[str, Any]], digest: str, v1: dict[str, Any] | None
) -> tuple[dict[str, list[dict[str, Any]]], str | None]:
    """Frozen v1 per-item outcomes for this set, aligned to ``items``; or a reason why not."""

    if v1 is None:
        return {}, "v1 results not loaded"
    section = v1["sets"].get(name)
    if section is None:
        return {}, "set not in the v1 results"
    if section["sha256"] != digest:
        return {}, "input differs from the v1 input (sha256)"
    out: dict[str, list[dict[str, Any]]] = {}
    for strategy in (HISTORICAL, f"gate+{HISTORICAL}"):
        rows = {row["item_id"]: row for row in section["strategies"][strategy]["items"]}
        if set(rows) != {item["item_id"] for item in items}:
            return {}, "generated item set differs from the v1 item set"
        out[strategy] = [rows[item["item_id"]] for item in items]
    return out, None


def evaluate(
    items: list[dict[str, Any]],
    *,
    name: str,
    digest: str,
    v1: dict[str, Any] | None,
    gate_layer: bool = True,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    outcomes: dict[str, list[dict[str, Any]]] = {}
    for strategy, verifier in strategies().items():
        rows = asyncio.run(_run(verifier, items))
        outcomes[strategy] = rows
        by_category: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
        by_label: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
        for item, row in zip(items, rows, strict=True):
            by_category[item["category"]].append((row["accepted"], item["supported"]))
            by_label[item["label"]].append((row["accepted"], item["supported"]))
        latencies = sorted(row["latency_ms"] for row in rows)
        results[strategy] = {
            "algorithm": verifier.name,
            "overall": _summary(
                [(r["accepted"], i["supported"]) for i, r in zip(items, rows, strict=True)]
            ),
            "by_label": {
                label: {"accept_rate": _rate(sum(a for a, _ in rows_), len(rows_))}
                for label, rows_ in sorted(by_label.items())
            },
            "by_category": {key: _summary(value) for key, value in sorted(by_category.items())},
            "latency_ms": {
                "median": round(median(latencies), 3),
                "p95": latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))],
            },
            "items": rows,
        }
    gold = [item["supported"] for item in items]
    candidate_scores = [row["score"] for row in outcomes[CANDIDATE]]
    curve = risk_coverage(candidate_scores, gold)
    legacy = row_order_aurc(candidate_scores, gold)
    curve["aurc_v1_row_order"] = round(legacy, 4) if legacy is not None else None
    results[CANDIDATE]["risk_coverage"] = curve
    comparisons: dict[str, Any] = {
        "same_gate": _compare(
            items,
            outcomes[BASELINE],
            outcomes[f"gate+{CANDIDATE}"],
            (BASELINE, f"gate+{CANDIDATE}"),
        ),
        "gate_asymmetric": {
            **_compare(items, outcomes[BASELINE], outcomes[CANDIDATE], (BASELINE, CANDIDATE)),
            "note": "candidate has no gate, baseline does: not like-for-like",
        },
    }
    frozen, reason = _historical(name, items, digest, v1)
    if frozen:
        comparisons["verifier_only_vs_v1"] = _compare(
            items, frozen[HISTORICAL], outcomes[CANDIDATE], (HISTORICAL, CANDIDATE)
        )
        comparisons["same_gate_vs_v1"] = _compare(
            items,
            frozen[f"gate+{HISTORICAL}"],
            outcomes[f"gate+{CANDIDATE}"],
            (f"gate+{HISTORICAL}", f"gate+{CANDIDATE}"),
        )
    else:
        comparisons["vs_v1_not_reported"] = reason
    report: dict[str, Any] = {
        "items": len(items),
        "labels": dict(sorted(_count(item["label"] for item in items).items())),
        "strategies": results,
        "comparisons": comparisons,
    }
    if gate_layer:
        report["gate_layer"] = _gate_layer(items)
    return report


def _count(values: Any) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for value in values:
        counts[value] += 1
    return counts


def _code_version() -> dict[str, Any]:
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True
    ).stdout.strip()
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "backend/app", "scripts/eval"],
        cwd=REPO,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return {"commit": head or None, "uncommitted_changes_in_code": bool(dirty)}


def _load_v1() -> dict[str, Any] | None:
    path, pinned = V1_RESULTS
    if not path.exists():
        return None
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pinned:
        raise SystemExit(f"{path} changed: frozen v1 results must not be edited")
    loaded: dict[str, Any] = json.loads(raw)
    return loaded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", type=Path, help="pinned corpus JSONL for real_perturb")
    parser.add_argument(
        "--include-exposed",
        "--include-heldout",
        dest="include_exposed",
        action="store_true",
        help="also report the exposed v1 held-out sets (regression only)",
    )
    parser.add_argument("--json", type=Path)
    arguments = parser.parse_args()

    selected = dict(SETS)
    if arguments.include_exposed:
        selected.update(EXPOSED)
    v1 = _load_v1()
    report: dict[str, Any] = {
        "results_version": "verifier_layers_v2",
        "lineage": {
            "candidate_algorithm": CANDIDATE,
            "historical_algorithm": f"{HISTORICAL} (rules ca78946, script b60c092)",
            "historical_results": {
                "path": str(V1_RESULTS[0].relative_to(REPO)),
                "sha256": V1_RESULTS[1],
                "status": "frozen; read only for per-item comparison",
            },
            "aurc_metric": METRIC_ID,
            "code": _code_version(),
        },
        "python": platform.python_version(),
        "synthetic_or_generated": True,
        "not_run": dict(NOT_RUN),
        "sets": {},
    }
    for name, (path, pinned) in selected.items():
        items, digest = _load(path, pinned)
        report["sets"][name] = {
            "path": str(path.relative_to(REPO)),
            "sha256": digest,
            "role": ROLES[name],
            **evaluate(items, name=name, digest=digest, v1=v1),
        }
    if arguments.corpus is not None:
        digest = hashlib.sha256(arguments.corpus.read_bytes()).hexdigest()
        if digest not in KNOWN_CORPORA:
            raise SystemExit(f"{arguments.corpus}: sha256 {digest} is not a pinned corpus input")
        items, _ = real_perturbations(arguments.corpus)
        report["sets"]["real_perturb"] = {
            "path": KNOWN_CORPORA[digest],
            "sha256": digest,
            "role": ROLES["real_perturb"],
            "generator": f"real_perturbations(seed={PERTURB_SEED}) with {CANDIDATE} semantics",
            **evaluate(items, name="real_perturb", digest=digest, v1=v1, gate_layer=False),
        }
    else:
        report["not_run"]["real_perturb"] = "no --corpus given (the corpus text is not in git)"

    for name, section in report["sets"].items():
        print(f"== {name} ({section['items']} items, {section['role']})")
        if "gate_layer" in section:
            gate = section["gate_layer"]
            print(
                f"  gate layer: {gate['pass_rate']['k']}/{gate['passages']} passages pass"
                f" {gate['reject_reasons']}"
            )
        for strategy, result in section["strategies"].items():
            overall = result["overall"]
            far, frr = overall["false_accept_rate"], overall["false_reject_rate"]
            print(
                f"  {strategy:24s} FAR {far['k']}/{far['n']}  FRR {frr['k']}/{frr['n']}"
                f"  bal.acc {overall['balanced_accuracy']}"
                f"  p50 {result['latency_ms']['median']:.2f}ms"
            )
        for key, comparison in section["comparisons"].items():
            if isinstance(comparison, str):
                print(f"  {key}: {comparison}")
                continue
            item, passage = comparison["item_level"], comparison["passage_level"]
            print(
                f"  {key}: {comparison['candidate']} {item['correct_candidate']}/{item['n']} vs"
                f" {comparison['baseline']} {item['correct_baseline']}/{item['n']}"
                f" McNemar p={item['mcnemar_exact_p']}"
                f" d_acc={passage['accuracy_difference_cluster_bootstrap95']}"
                f" sign-flip p={passage['sign_flip']['p_value']}"
            )
        curve = section["strategies"][CANDIDATE]["risk_coverage"]
        print(
            f"  {CANDIDATE} AURC {curve['aurc']} (optimal {curve['optimal_aurc']},"
            f" excess {curve['excess_aurc']}; v1 row-order definition {curve['aurc_v1_row_order']})"
        )
    for name, reason in report["not_run"].items():
        print(f"  not run: {name} - {reason}")
    if arguments.json:
        arguments.json.parent.mkdir(parents=True, exist_ok=True)
        arguments.json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
