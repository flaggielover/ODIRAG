"""Synthetic WP-VER thread-pool replay and offline WP-JDG request sizing.

PYTHONPATH=backend python scripts/eval/claim_shadow_replay.py
No settings, model credentials, network clients or human evaluation data.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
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
from app.rag.verification.claims import AtomicClaimExtractor
from app.rag.verification.hybrid import HybridClaimVerifier, HybridPolicy
from app.rag.verification.llm_judge import (
    SYSTEM_PROMPT,
    JudgeBudget,
    LLMClaimJudge,
    build_prompt,
)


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


def _signature(system: str, user: str, max_tokens: int) -> bytes:
    record = json.dumps(
        [system, user, max_tokens], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(record.encode()).digest()


class Meter:
    """Count prompts at the provider boundary. Keep no text, make no external calls."""

    model_name = "offline-counter"

    def __init__(self) -> None:
        self.calls = self.chars = self.output_cap = 0
        self.observed: list[bytes] = []

    async def complete(self, *, system: str, user: str, max_tokens: int) -> str:
        self.observed.append(_signature(system, user, max_tokens))
        self.calls += 1
        self.chars += len(system) + len(user)
        self.output_cap += max_tokens
        return '{"label":"not_supported","evidence":null,"quote":"","reason":"offline"}'


def _dispatch_matches(
    request: VerificationInput, result: VerificationResult, meter: Meter
) -> bool:
    """Rebuild each attempted prompt from the original citation order, outside timing."""
    claims = AtomicClaimExtractor().extract(
        request.answer, [h.chunk_id for h in request.cited_hits]
    )
    sent = result.metadata.get("judge_evidence")
    if not isinstance(sent, list):
        return False
    if len(claims) != len(sent) or len(sent) != len(result.claim_verdicts):
        return False
    expected = []
    expected_chars = 0
    texts = request.evidence_texts
    for claim, bound, verdict in zip(claims, sent, result.claim_verdicts, strict=True):
        if bound is None:
            if verdict.check.startswith("llm_judge"):
                return False
            continue
        indices = list(claim.citations) or list(range(1, len(texts) + 1))
        if (
            claim.invalid_citations
            or bound != indices
            or any(type(i) is not int or not 1 <= i <= len(texts) for i in bound)
        ):
            return False
        prompt = build_prompt(claim.text, [texts[i - 1] for i in indices], 6000)
        if prompt is None or prompt.left_out:
            return False
        expected.append(_signature(SYSTEM_PROMPT, prompt.user, 300))
        expected_chars += prompt.total_chars
    return (
        type(result.metadata.get("escalated")) is int
        and len(set(expected))
        == len(expected)
        == result.metadata["escalated"]
        == meter.calls
        <= 2
        and meter.chars == expected_chars
        and meter.output_cap == 300 * len(expected)
        and expected == meter.observed
    )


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
            c.check.startswith(("judge_error", "judge_timeout"))
            for c in result.claim_verdicts
        ),
        "dispatch_mismatches": int(not _dispatch_matches(request, result, meter)),
    }


def _observation(
    payload: dict[str, Any], primary: VerificationResult
) -> tuple[bool | None, str | None]:
    if skip := payload.get("skipped"):
        return None, skip
    observed = payload.get("results")
    if not isinstance(observed, list) or len(observed) != 1:
        return None, "invalid_observation"
    item = observed[0]
    if not isinstance(item, dict):
        return None, "invalid_observation"
    if error := item.get("error"):
        return None, error
    accepted = item.get("accepted")
    if (
        payload.get("mode") != "shadow"
        or item.get("verifier") != HybridClaimVerifier(judge=None).name
        or payload.get("primary")
        != {
            "verifier": primary.verifier,
            "accepted": primary.accepted,
            "reason": primary.reason,
        }
        or type(payload["primary"]["accepted"]) is not bool
        or type(accepted) is not bool
        or item.get("agrees_with_primary") is not (accepted == primary.accepted)
    ):
        return None, "invalid_observation"
    return accepted, None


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
    shadow, error = _observation(payload, primary)
    return {
        "latency_ms": elapsed,
        "primary": primary.accepted,
        "shadow": shadow,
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


class InvalidFixture(ValueError):
    """The public fixture cannot be paired unambiguously."""


def _valid_input(item: dict[str, Any]) -> bool:
    label = item.get("label")
    if label not in ("faithful", "supported", "not_supported", "contradicted"):
        return False
    if item.get("supported") is not (label in ("faithful", "supported")):
        return False
    if not all(
        isinstance(item.get(k), str) and item[k].strip()
        for k in ("answer", "query", "passage_id")
    ):
        return False
    evidence = item.get("evidence_list")
    if not isinstance(evidence, list) or not evidence:
        return False
    return all(
        isinstance(row, dict)
        and isinstance(row.get("title"), str)
        and isinstance(row.get("content"), str)
        and bool(row["content"].strip())
        for row in evidence
    )


def _batch(items: list[dict[str, Any]]) -> list[tuple[VerificationInput, bool]]:
    if not items:
        raise InvalidFixture
    batch = []
    seen = set()
    for item in items:
        key = item.get("item_id")
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise InvalidFixture
        seen.add(key)
        if not _valid_input(item):
            raise InvalidFixture
        batch.append((layers._request(item), item["supported"]))
    return batch


async def run(items: list[dict[str, Any]]) -> dict[str, Any]:
    batch = _batch(items)
    rows = []
    gate = EvidenceSufficiencyGate()
    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = Worker(pool)
        for request, supported in batch:
            row = await replay(worker, request)
            # Extra offline counterfactual only. Exclude this second coverage
            # assessment from shadow timing and the provider simulation.
            row["covered"] = gate.assess(request.query, request.cited_hits).sufficient
            row["supported"] = supported
            rows.append(row)
    # Separate pass: no judge (even a fake one) during the shadow measurements.
    budgets = [await projected(request) for request, _ in batch]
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
    reports: dict[str, dict[str, Any]] = {}
    status = 0
    summary: dict[str, Any] = {
        "synthetic_only": True,
        "real_model_calls": 0,
        "execution_authorized": False,
        "sets": reports,
    }
    for name, spec in layers.SETS.items():
        items, digest = layers._load(*spec)
        try:
            report = await run(items)
        except InvalidFixture:
            summary["error"] = "invalid_fixture"
            status = 2
            break
        reports[name] = {"input_sha256": digest, **report}
        simulation = report["simulation_only"]
        if report["paired"] != report["requests"] or any(
            simulation[k]
            for k in ("budget_exhausted", "judge_errors", "dispatch_mismatches")
        ):
            status = 1
    print(json.dumps(summary, indent=2, allow_nan=False))
    return status


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
