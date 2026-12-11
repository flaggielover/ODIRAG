# ruff: noqa: E501
"""Offline comparison of answer verifiers on synthetic challenge sets.

Runs the production lexical verifier and the ``lexical+rules-v0`` prototype on
identical inputs and reports confusion matrices, per-mutation results and an
exact McNemar test on the paired accept/reject decisions.

Data sets (both synthetic, single-author, NOT independent evaluation data):
  dev      scripts/audit/probe_answer_validator.py passages (the rules were
           designed while looking at these; results are optimistic by design)
  heldout  data/evaluation/v2/verifier_challenge_v0.jsonl (pre-registered in
           commit 2f4c1f2 before the rules existed; same author, so still
           optimistic, but not tuned against)

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/verifier_shadow_experiment.py [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app.evaluation.statistics import mcnemar_exact, wilson_interval
from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    CompositeAnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
)
from app.retrieval.models import RetrievalHit

REPO = Path(__file__).resolve().parents[2]
HELDOUT = REPO / "data" / "evaluation" / "v2" / "verifier_challenge_v0.jsonl"
HELDOUT_SHA256 = "fa8e3b04184e28d6f0fb6705bdc6097019c0105817d2d2b06b0dc5b8d49227a2"


def _dev_items() -> list[dict[str, Any]]:
    path = REPO / "scripts" / "audit" / "probe_answer_validator.py"
    spec = importlib.util.spec_from_file_location("probe_answer_validator", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    items = []
    for index, (query, title, content, answers) in enumerate(module.PASSAGES, start=1):
        for mutation, answer in answers.items():
            items.append(
                {
                    "item_id": f"dev-p{index}-{mutation}",
                    "passage_id": f"dev-p{index}",
                    "query": query,
                    "title": title,
                    "evidence": content,
                    "answer": answer,
                    "label": "faithful" if mutation.startswith("faithful") else "unfaithful",
                    "mutation": mutation,
                }
            )
    return items


def _heldout_items() -> list[dict[str, Any]]:
    raw = HELDOUT.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != HELDOUT_SHA256:
        raise SystemExit(f"held-out set changed after pre-registration: {digest}")
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


async def _run(items: list[dict[str, Any]]) -> dict[str, Any]:
    gate = EvidenceSufficiencyGate()
    lexical = LexicalAnswerVerifier(gate)
    composite = CompositeAnswerVerifier(LexicalAnswerVerifier(gate))
    # Rules alone (base always accepts) isolate what the rule checks detect
    # independently of the lexical pre-gate.
    rules_only = CompositeAnswerVerifier(_AcceptAll(), name="rules-v0-only")
    rows = []
    for item in items:
        hit = RetrievalHit(
            f"{item['passage_id']}-c1",
            f"{item['passage_id']}-d1",
            item["evidence"],
            item["title"],
            "https://example.gov.cn/synthetic",
            0.9,
            metadata={"official_status": "official"},
        )
        request = VerificationInput(item["query"], item["answer"], (hit,))
        results = {
            verifier.name: await verifier.verify(request)
            for verifier in (lexical, composite, rules_only)
        }
        rows.append(
            {
                "item_id": item["item_id"],
                "label": item["label"],
                "mutation": item["mutation"],
                **{
                    name: {
                        "accepted": result.accepted,
                        "reason": result.reason,
                        "flags": [v.check for v in result.claim_verdicts],
                    }
                    for name, result in results.items()
                },
            }
        )
    return _summarise(rows)


class _AcceptAll:
    name = "accept-all"

    async def verify(self, request: VerificationInput):  # type: ignore[no-untyped-def]
        from app.rag.verification import VerificationResult

        return VerificationResult(self.name, True, "accept_all")


def _summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    names = ["lexical-constraint-v1", "lexical+rules-v0", "rules-v0-only"]
    summary: dict[str, Any] = {"n": len(rows), "verifiers": {}}
    for name in names:
        confusion = Counter((row["label"], row[name]["accepted"]) for row in rows)
        faithful = confusion[("faithful", True)] + confusion[("faithful", False)]
        unfaithful = confusion[("unfaithful", True)] + confusion[("unfaithful", False)]
        by_mutation: dict[str, Counter[str]] = defaultdict(Counter)
        for row in rows:
            by_mutation[row["mutation"]]["accepted" if row[name]["accepted"] else "rejected"] += 1
        summary["verifiers"][name] = {
            "faithful_accepted": confusion[("faithful", True)],
            "faithful_total": faithful,
            "faithful_accept_rate_wilson95": wilson_interval(confusion[("faithful", True)], faithful),
            "unfaithful_accepted": confusion[("unfaithful", True)],
            "unfaithful_total": unfaithful,
            "unfaithful_accept_rate_wilson95": wilson_interval(
                confusion[("unfaithful", True)], unfaithful
            ),
            "by_mutation": {key: dict(value) for key, value in sorted(by_mutation.items())},
        }
    # Paired comparison lexical vs composite on "correct decision" per item.
    def correct(row: dict[str, Any], name: str) -> bool:
        return row[name]["accepted"] == (row["label"] == "faithful")

    b = sum(1 for r in rows if correct(r, "lexical-constraint-v1") and not correct(r, "lexical+rules-v0"))
    c = sum(1 for r in rows if not correct(r, "lexical-constraint-v1") and correct(r, "lexical+rules-v0"))
    summary["paired_lexical_vs_composite"] = {
        "only_lexical_correct": b,
        "only_composite_correct": c,
        "mcnemar_exact_p": mcnemar_exact(b, c),
    }
    summary["rows"] = rows
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False
    ).stdout.strip()
    report = {
        "experiment": "verifier_shadow_offline_v0",
        "code_version": commit,
        "heldout_sha256": HELDOUT_SHA256,
        "caveat": (
            "Synthetic single-author items; no human adjudication; not an estimate of "
            "production verifier quality. Dev results are optimistic (rules designed on them)."
        ),
        "dev": asyncio.run(_run(_dev_items())),
        "heldout": asyncio.run(_run(_heldout_items())),
    }
    for split in ("dev", "heldout"):
        part = report[split]
        print(f"== {split} (n={part['n']})")
        for name, stats in part["verifiers"].items():
            print(
                f"  {name:24s} faithful accepted {stats['faithful_accepted']}/{stats['faithful_total']}"
                f"  unfaithful accepted {stats['unfaithful_accepted']}/{stats['unfaithful_total']}"
            )
            print(f"    by mutation: {stats['by_mutation']}")
        print(f"  paired: {part['paired_lexical_vs_composite']}")
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
