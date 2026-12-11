"""Layered verifier experiment (Phase 3): each verification layer measured on its own.

Layers / strategies
  gate                  production query-coverage gate (EvidenceSufficiencyGate.assess),
                        answer-independent: measured per passage, not per answer
  lexical               production answer validator (gate + lexical claim checks)
  lexical+rules-v0      Phase 1 composite (lexical + targeted rule checks)
  claims-rules-v1       atomic claims + deterministic semantic rules, WITHOUT the gate
  gate+claims-rules-v1  the production-shaped pipeline (both must accept)
  nli / llm / hybrid    reported as not run when no local model / endpoint exists;
                        hybrid-v1 without a judge is identical to claims-rules-v1

Sets (all synthetic or rule-generated; none is independent human-labelled data)
  dev_v2           data/evaluation/v2/verifier_claims_dev_v2.jsonl        development
  phenomena_v1     data/evaluation/v2/verifier_phenomena_dev_v1.jsonl     development
  real_perturb     rule-generated perturbations of real policy excerpts   development stress
                   (Phase 2 candidate corpus; labels by construction)
  heldout_v2       data/evaluation/v2/verifier_claims_heldout_v2.jsonl    pinned, report only
  heldout_v0       data/evaluation/v2/verifier_challenge_v0.jsonl         pinned, report only

Held-out sets are hash-pinned and only read with --include-heldout. Thresholds and
rules were chosen on the development sets before the held-out sets were read.

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/verifier_layers.py \
      [--corpus path/to/candidate_corpus_v1/documents.jsonl] [--include-heldout] [--json out]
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
from app.rag.verification.claim_verifier import ClaimRulesVerifier
from app.rag.verification.semantics import dates, quantities
from app.retrieval.models import RetrievalHit

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data/evaluation/v2"
SETS = {
    "dev_v2": (DATA / "verifier_claims_dev_v2.jsonl", None),
    "phenomena_v1": (DATA / "verifier_phenomena_dev_v1.jsonl", None),
}
HELDOUT = {
    "heldout_v2": (
        DATA / "verifier_claims_heldout_v2.jsonl",
        "6d56d53866b7a6652104b7affd298434d78d31c2643796b73493a9549df60468",
    ),
    "heldout_v0": (
        DATA / "verifier_challenge_v0.jsonl",
        "fa8e3b04184e28d6f0fb6705bdc6097019c0105817d2d2b06b0dc5b8d49227a2",
    ),
}
DEFAULT_CORPUS = DATA / "candidate_corpus_v1/documents.jsonl"
PERTURB_SEED = 20261211
BASELINE, CANDIDATE = "lexical+rules-v0", "claims-rules-v1"


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
def _load(path: Path, pinned: str | None) -> tuple[list[dict[str, Any]], str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if pinned is not None and digest != pinned:
        raise SystemExit(f"{path} changed: held-out data must not be edited")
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


def _item(doc: dict[str, Any], variant: str, answer: str, label: str, evidence: Any) -> dict:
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
    "llm-judge-v1": "no LLM endpoint configured for research; paid APIs not approved",
    "hybrid-v1(claims-rules-v1->nli|llm)": "needs a judge backend; without one it equals "
    "claims-rules-v1 by construction",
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


def risk_coverage(scores: list[float], gold: list[bool]) -> dict[str, Any]:
    """Accept the top-k answers by score; risk = share of accepted that are unsupported."""

    order = sorted(range(len(scores)), key=lambda index: -scores[index])
    curve, risks = [], []
    wrong = 0
    for rank, index in enumerate(order, 1):
        wrong += 0 if gold[index] else 1
        risks.append(wrong / rank)
        if rank == len(order) or scores[order[rank]] != scores[index]:
            curve.append(
                {
                    "threshold": round(scores[index], 4),
                    "coverage": round(rank / len(order), 4),
                    "risk": round(wrong / rank, 4),
                }
            )
    if not risks:
        return {"aurc": None, "optimal_aurc": None, "excess_aurc": None, "curve": curve}
    # Optimal AURC: every supported answer ranked before every unsupported one.
    ranked = sorted(gold, reverse=True)
    optimal, wrong = [], 0
    for rank, is_supported in enumerate(ranked, 1):
        wrong += 0 if is_supported else 1
        optimal.append(wrong / rank)
    aurc = sum(risks) / len(risks)
    best = sum(optimal) / len(optimal)
    return {
        "aurc": round(aurc, 4),
        "optimal_aurc": round(best, 4),
        "excess_aurc": round(aurc - best, 4),
        "curve": curve,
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
    items: list[dict[str, Any]], base: list[dict[str, Any]], cand: list[dict[str, Any]]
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

    return {
        "baseline": BASELINE,
        "candidate": CANDIDATE,
        "correct_only_baseline": only_a,
        "correct_only_candidate": only_b,
        "mcnemar_exact_p": round(mcnemar_exact(only_a, only_b), 6),
        "accuracy_difference_cluster_bootstrap95": {
            key: round(value, 4) if isinstance(value, float) else value
            for key, value in accuracy.items()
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


def evaluate(items: list[dict[str, Any]], *, gate_layer: bool = True) -> dict[str, Any]:
    results: dict[str, Any] = {}
    outcomes: dict[str, list[dict[str, Any]]] = {}
    for name, verifier in strategies().items():
        rows = asyncio.run(_run(verifier, items))
        outcomes[name] = rows
        by_category: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
        by_label: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
        for item, row in zip(items, rows, strict=True):
            by_category[item["category"]].append((row["accepted"], item["supported"]))
            by_label[item["label"]].append((row["accepted"], item["supported"]))
        latencies = sorted(row["latency_ms"] for row in rows)
        results[name] = {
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
    results[CANDIDATE]["risk_coverage"] = risk_coverage(
        [row["score"] for row in outcomes[CANDIDATE]], gold
    )
    report: dict[str, Any] = {
        "items": len(items),
        "labels": dict(sorted(_count(item["label"] for item in items).items())),
        "strategies": results,
        "comparison": _compare(items, outcomes[BASELINE], outcomes[CANDIDATE]),
    }
    if gate_layer:
        report["gate_layer"] = _gate_layer(items)
    return report


def _count(values: Any) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for value in values:
        counts[value] += 1
    return counts


def _code_version() -> str | None:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True
    )
    return completed.stdout.strip() or None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--include-heldout", action="store_true")
    parser.add_argument("--json", type=Path)
    arguments = parser.parse_args()

    selected = dict(SETS)
    if arguments.include_heldout:
        selected.update(HELDOUT)
    report: dict[str, Any] = {
        "code_version": _code_version(),
        "python": platform.python_version(),
        "synthetic_or_generated": True,
        "not_run": NOT_RUN,
        "sets": {},
    }
    for name, (path, pinned) in selected.items():
        items, digest = _load(path, pinned)
        report["sets"][name] = {
            "path": str(path.relative_to(REPO)),
            "sha256": digest,
            "role": "heldout (report only)" if pinned else "development",
            **evaluate(items),
        }
    if arguments.corpus.exists():
        items, digest = real_perturbations(arguments.corpus)
        report["sets"]["real_perturb"] = {
            "path": (
                str(arguments.corpus.resolve().relative_to(REPO))
                if arguments.corpus.resolve().is_relative_to(REPO)
                else arguments.corpus.name
            ),
            "sha256": digest,
            "role": "development stress (rule-generated labels)",
            **evaluate(items, gate_layer=False),
        }
    else:
        report["not_run"]["real_perturb"] = f"corpus not found: {arguments.corpus}"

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
                f"  {strategy:24s} FAR {far['value']:.3f} {far['wilson95']}"
                f"  FRR {frr['value']:.3f} {frr['wilson95']}"
                f"  bal.acc {overall['balanced_accuracy']}"
                f"  p50 {result['latency_ms']['median']:.2f}ms"
            )
        comparison = section["comparison"]
        print(
            f"  {CANDIDATE} vs {BASELINE}: only-base {comparison['correct_only_baseline']}"
            f" only-cand {comparison['correct_only_candidate']}"
            f" McNemar p={comparison['mcnemar_exact_p']}"
            f" d_acc={comparison['accuracy_difference_cluster_bootstrap95']}"
        )
        curve = section["strategies"][CANDIDATE]["risk_coverage"]
        print(
            f"  {CANDIDATE} AURC {curve['aurc']} (optimal {curve['optimal_aurc']},"
            f" excess {curve['excess_aurc']})"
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
