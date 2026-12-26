"""Synthetic WP-VER thread-pool replay and offline WP-JDG request sizing.

PYTHONPATH=backend python scripts/eval/claim_shadow_replay.py
No settings, model credentials, network clients or human evaluation data.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import threading
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from typing import Any
from weakref import WeakKeyDictionary

import verifier_layers as layers

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    LexicalAnswerVerifier,
    VerificationInput,
    VerificationResult,
    run_shadow_verifiers,
)
from app.rag.verification.hybrid import HybridClaimVerifier, HybridPolicy
from app.rag.verification.llm_judge import JudgeBudget, LLMClaimJudge


class ShadowBusy(RuntimeError):
    """An earlier replay on this pool has not finished."""


_capacity: WeakKeyDictionary[ThreadPoolExecutor, threading.BoundedSemaphore] = (
    WeakKeyDictionary()
)
_registry_lock = threading.Lock()


class Worker:
    """Admit at most one replay per pool, including abandoned requests."""

    name = "hybrid-v2-shadow-offline"

    def __init__(self, pool: ThreadPoolExecutor) -> None:
        self.pool = pool
        with _registry_lock:
            self._slot = _capacity.setdefault(pool, threading.BoundedSemaphore(1))

    @staticmethod
    def _rules(request: VerificationInput) -> VerificationResult:
        return asyncio.run(HybridClaimVerifier(judge=None).verify(request))

    async def verify(self, request: VerificationInput) -> VerificationResult:
        if not self._slot.acquire(blocking=False):
            raise ShadowBusy
        try:
            job = self.pool.submit(self._rules, request)
        except BaseException:
            self._slot.release()
            raise
        # A timeout cancels the waiter, not a running thread. Shield even
        # queued work: cancelling its Future can leave an entry in the queue.
        job.add_done_callback(lambda _: self._slot.release())
        result = asyncio.wrap_future(job)
        # Consume a possible late error after the waiter has already left.
        result.add_done_callback(
            lambda done: None if done.cancelled() else done.exception()
        )
        return await asyncio.shield(result)


class Meter:
    """Count prompts at the provider boundary. Keep no text, make no external calls."""

    model_name = "offline-counter"

    def __init__(self) -> None:
        self.calls = self.chars = self.output_cap = 0

    async def complete(self, *, system: str, user: str, max_tokens: int) -> str:
        self.calls += 1
        self.chars += len(system) + len(user)
        self.output_cap += max_tokens
        return '{"label":"not_supported","evidence":null,"quote":"","reason":"offline"}'


async def projected(request: VerificationInput) -> dict[str, int]:
    meter = Meter()
    judge = LLMClaimJudge(meter, JudgeBudget(max_calls=2))
    result = await HybridClaimVerifier(
        judge=judge, policy=HybridPolicy(max_escalations=2)
    ).verify(request)
    return {
        "simulated_calls": meter.calls,
        "prompt_chars": meter.chars,
        "max_output_tokens": meter.output_cap,
        "budget_exhausted": sum(
            c.check.startswith("budget_exhausted") for c in result.claim_verdicts
        ),
        "judge_errors": sum(
            c.check.startswith("judge_error") for c in result.claim_verdicts
        ),
    }


async def replay(
    worker: Worker, request: VerificationInput, budget_s: float = 0.15
) -> dict[str, Any]:
    primary = await LexicalAnswerVerifier(EvidenceSufficiencyGate()).verify(request)
    snapshot = copy.deepcopy((primary, request))
    start = perf_counter()
    payload = await run_shadow_verifiers(
        [worker], request, primary, timeout_seconds=budget_s
    )
    elapsed = 1000 * (perf_counter() - start)
    if snapshot != (primary, request):
        raise RuntimeError("shadow changed its input or primary decision")
    item = payload["results"][0] if payload["results"] else {}
    error = payload.get("skipped") or item.get("error")
    return {
        "latency_ms": elapsed,
        "primary": primary.accepted,
        "shadow": item.get("accepted"),
        "error": error,
        "late": elapsed > 1000 * budget_s,
    }


def coverage_comparison(paired: list[dict[str, Any]]) -> dict[str, int]:
    """Keep every paired item, including failures at the shared coverage gate."""
    blocked = [r for r in paired if not r["covered"]]
    if any(r["primary"] for r in blocked):
        raise ValueError("primary accepted without evidence coverage")
    return {
        "blocked": len(blocked),
        "blocked_supported": sum(r["supported"] for r in blocked),
        "blocked_shadow_accepts": sum(r["shadow"] for r in blocked),
        "false_accepts": sum(
            r["covered"] and r["shadow"] and not r["supported"] for r in paired
        ),
        "false_rejects": sum(
            not (r["covered"] and r["shadow"]) and r["supported"] for r in paired
        ),
        "disagreements": sum(
            r["primary"] != (r["covered"] and r["shadow"]) for r in paired
        ),
    }


async def run(items: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    gate = EvidenceSufficiencyGate()
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = Worker(pool)
        for item in items:
            request = layers._request(item)
            row = await replay(worker, request)
            # Extra offline counterfactual only. Exclude this second coverage
            # assessment from shadow timing and the provider simulation.
            row["covered"] = gate.assess(request.query, request.cited_hits).sufficient
            row["supported"] = item["supported"]
            rows.append(row)
    # Separate pass: no judge (even a fake one) during the shadow measurements.
    budgets = [await projected(layers._request(item)) for item in items]
    scored = [
        r for r in rows if not r["error"] and not r["late"] and r["shadow"] is not None
    ]
    times = sorted(r["latency_ms"] for r in rows)
    return {
        "requests": len(rows),
        "paired": len(scored),
        "late": sum(r["late"] for r in rows),
        "errors_or_skips": sum(bool(r["error"]) for r in rows),
        "disagreements": sum(r["primary"] != r["shadow"] for r in scored),
        "shadow_p95_ms": round(times[math.ceil(len(times) * 0.95) - 1], 3),
        "supported": sum(r["supported"] for r in scored),
        "unsupported": sum(not r["supported"] for r in scored),
        "errors": {
            method: {
                "false_accepts": sum(r[method] and not r["supported"] for r in scored),
                "false_rejects": sum(not r[method] and r["supported"] for r in scored),
            }
            for method in ("primary", "shadow")
        },
        "shadow_with_coverage": coverage_comparison(scored),
        "simulation_only": {k: sum(b[k] for b in budgets) for k in budgets[0]},
    }


async def main() -> int:
    reports = {}
    for name, spec in layers.SETS.items():
        items, digest = layers._load(*spec)
        reports[name] = {"input_sha256": digest, **await run(items)}
    print(
        json.dumps(
            {"synthetic_only": True, "real_model_calls": 0, "sets": reports}, indent=2
        )
    )
    return int(any(r["paired"] != r["requests"] for r in reports.values()))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
