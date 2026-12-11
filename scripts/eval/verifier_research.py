"""Verifier research runner: per-phenomenon comparison of answer verifiers.

Sets (all synthetic, single author; NOT independent evaluation data):
  phenomena  data/evaluation/v2/verifier_phenomena_dev_v1.jsonl - development
             set by phenomenon (numbers, Chinese numerals, dates, negation,
             exceptions, actors, conditions, cross-sentence/paragraph/document)
  heldout    data/evaluation/v2/verifier_challenge_v0.jsonl - read-only,
             SHA-256 pinned; reported, never used to choose thresholds

Verifiers: the production lexical verifier, lexical+rules-v0, and - only if
``--nli-model`` names a local model directory and torch/transformers are
installed - nli:<model> and nli+rules. A verifier that cannot run is reported
as not run with the reason; no numbers are produced for it.

Usage (repo root):
  PYTHONPATH=backend python scripts/eval/verifier_research.py \
      [--nli-model /path/to/local/nli-model] [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import platform
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

from app.evaluation.statistics import wilson_interval
from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    AnswerVerifier,
    CompositeAnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
)
from app.rag.verification.nli import NLIClaimVerifier, TransformersNLIBackend
from app.retrieval.models import RetrievalHit

REPO = Path(__file__).resolve().parents[2]
PHENOMENA = REPO / "data/evaluation/v2/verifier_phenomena_dev_v1.jsonl"
HELDOUT = REPO / "data/evaluation/v2/verifier_challenge_v0.jsonl"
HELDOUT_SHA256 = "fa8e3b04184e28d6f0fb6705bdc6097019c0105817d2d2b06b0dc5b8d49227a2"


def _load(path: Path, *, pinned: str | None = None) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    if pinned is not None and hashlib.sha256(raw).hexdigest() != pinned:
        raise SystemExit(f"{path} changed: held-out data must not be edited")
    items = []
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        evidence = item["evidence"]
        if isinstance(evidence, str):  # held-out v0 schema
            evidence = [{"title": item["title"], "content": evidence}]
        item["evidence_list"] = evidence
        item["supported"] = item["label"] in {"supported", "faithful"}
        item.setdefault("category", item.get("mutation", "unknown"))
        items.append(item)
    return items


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


def _summary(rows: list[tuple[bool, bool]]) -> dict[str, Any]:
    tp = sum(1 for accepted, gold in rows if accepted and gold)
    fp = sum(1 for accepted, gold in rows if accepted and not gold)
    fn = sum(1 for accepted, gold in rows if not accepted and gold)
    tn = sum(1 for accepted, gold in rows if not accepted and not gold)
    unsupported, supported = fp + tn, tp + fn

    def rate(numerator: int, denominator: int) -> dict[str, Any] | None:
        if denominator == 0:
            return None
        low, high = wilson_interval(numerator, denominator)
        return {
            "value": numerator / denominator,
            "n": denominator,
            "wilson95": [round(low, 4), round(high, 4)],
        }

    return {
        "confusion": {
            "accept_supported": tp,
            "accept_unsupported": fp,
            "reject_supported": fn,
            "reject_unsupported": tn,
        },
        "false_accept_rate": rate(fp, unsupported),
        "false_reject_rate": rate(fn, supported),
    }


async def _run(verifier: AnswerVerifier, items: list[dict[str, Any]]) -> dict[str, Any]:
    outcomes = []
    for item in items:
        result = await verifier.verify(_request(item))
        outcomes.append(
            {
                "item_id": item["item_id"],
                "category": item["category"],
                "label": item["label"],
                "accepted": result.accepted,
                "reason": result.reason,
                "latency_ms": round(result.latency_ms, 3),
            }
        )
    by_category: dict[str, list[tuple[bool, bool]]] = defaultdict(list)
    for item, outcome in zip(items, outcomes, strict=True):
        by_category[item["category"]].append((outcome["accepted"], item["supported"]))
    return {
        "status": "run",
        "overall": _summary(
            [(o["accepted"], i["supported"]) for i, o in zip(items, outcomes, strict=True)]
        ),
        "by_category": {name: _summary(rows) for name, rows in sorted(by_category.items())},
        "median_latency_ms": round(median(o["latency_ms"] for o in outcomes), 3),
        "items": outcomes,
    }


def _verifiers(nli_model: str | None) -> tuple[dict[str, AnswerVerifier], dict[str, str]]:
    lexical = LexicalAnswerVerifier(EvidenceSufficiencyGate())
    verifiers: dict[str, AnswerVerifier] = {
        "lexical": lexical,
        "lexical+rules-v0": CompositeAnswerVerifier(lexical),
    }
    not_run: dict[str, str] = {}
    if nli_model is None:
        not_run["nli"] = "no --nli-model given (no model is available in this environment)"
        return verifiers, not_run
    backend = TransformersNLIBackend(nli_model)
    try:
        backend._load()
    except Exception as exc:  # report, never fabricate
        not_run[f"nli:{backend.name}"] = f"{type(exc).__name__}: {exc}"[:300]
        return verifiers, not_run
    nli = NLIClaimVerifier(backend)
    verifiers[nli.name] = nli
    verifiers[f"{nli.name}+rules"] = CompositeAnswerVerifier(nli, name=f"{nli.name}+rules")
    return verifiers, not_run


def _code_version() -> str | None:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() or None


async def _collect(
    sets: dict[str, list[dict[str, Any]]], verifiers: dict[str, AnswerVerifier]
) -> dict[str, Any]:
    return {
        set_name: {name: await _run(verifier, items) for name, verifier in verifiers.items()}
        for set_name, items in sets.items()
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--nli-model", help="local NLI model directory")
    parser.add_argument("--json", type=Path, help="write the full report here")
    arguments = parser.parse_args()
    sets = {"phenomena_dev": _load(PHENOMENA), "heldout_v0": _load(HELDOUT, pinned=HELDOUT_SHA256)}
    verifiers, not_run = _verifiers(arguments.nli_model)
    report: dict[str, Any] = {
        "code_version": _code_version(),
        "python": platform.python_version(),
        "synthetic": True,
        "sets": {
            name: {
                "items": len(items),
                "sha256": hashlib.sha256(
                    (PHENOMENA if name == "phenomena_dev" else HELDOUT).read_bytes()
                ).hexdigest(),
            }
            for name, items in sets.items()
        },
        "not_run": not_run,
        "results": {},
    }
    report["results"] = asyncio.run(_collect(sets, verifiers))
    for set_name, results in report["results"].items():
        print(f"== {set_name} ({len(sets[set_name])} items)")
        for name, result in results.items():
            far = result["overall"]["false_accept_rate"]
            frr = result["overall"]["false_reject_rate"]
            print(
                f"  {name:24s} false-accept {far['value']:.2f} (n={far['n']})"
                f"  false-reject {frr['value']:.2f} (n={frr['n']})"
            )
    for name, reason in not_run.items():
        print(f"  {name}: not run - {reason}")
    if arguments.json is not None:
        arguments.json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
