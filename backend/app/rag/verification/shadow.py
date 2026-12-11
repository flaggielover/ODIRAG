"""Shadow verification: run candidate verifiers without affecting answers."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from time import perf_counter
from typing import Any

from app.metrics import classify_error
from app.rag.verification.base import AnswerVerifier, VerificationInput, VerificationResult


async def run_shadow_verifiers(
    verifiers: Sequence[AnswerVerifier],
    request: VerificationInput,
    primary: VerificationResult,
    *,
    timeout_seconds: float,
) -> dict[str, Any]:
    """Run each shadow verifier on the same input as the primary one.

    Never raises and never mutates ``primary``; failures and timeouts are
    recorded as data. The caller must not let the returned payload influence
    the answer.
    """

    results: list[dict[str, Any]] = []
    for verifier in verifiers:
        started = perf_counter()
        name = str(getattr(verifier, "name", type(verifier).__name__))
        try:
            result = await asyncio.wait_for(verifier.verify(request), timeout=timeout_seconds)
        except Exception as exc:  # shadow failures are data, not errors
            results.append(
                {
                    "verifier": name,
                    "accepted": None,
                    "agrees_with_primary": None,
                    "error": f"{type(exc).__name__}:{classify_error(exc)}",
                    "latency_ms": round((perf_counter() - started) * 1000, 3),
                }
            )
            continue
        payload = result.as_dict()
        payload["agrees_with_primary"] = result.accepted == primary.accepted
        results.append(payload)
    return {
        "mode": "shadow",
        "primary": {
            "verifier": primary.verifier,
            "accepted": primary.accepted,
            "reason": primary.reason,
        },
        "results": results,
    }
