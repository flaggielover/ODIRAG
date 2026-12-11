"""Phase 1.5 reverse review: shadow verification must not cost the request.

Phase 1 ran the rule checks synchronously inside ``async def``; the
``asyncio.wait_for`` timeout could not interrupt them, so a 250 ms timeout
did not bound anything (scripts/perf/shadow_verifier_latency.py measured
1.6 s for a 3 000-character answer, during which the event loop served no
other request).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence

import pytest

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    Claim,
    ClaimVerdict,
    CompositeAnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
    rules,
    run_shadow_verifiers,
)
from app.retrieval.models import RetrievalHit


class _BlockingCheck:
    name = "blocking"

    def check(
        self, claim: Claim, evidence_texts: Sequence[str], query: str = ""
    ) -> ClaimVerdict | None:
        time.sleep(0.4)  # stands in for CPU-bound rule evaluation
        return None


def _request(
    answer: str = "软件企业可以申请研发补助。", evidence: str = "软件企业可以申请研发补助。"
):
    hit = RetrievalHit(
        chunk_id="c1",
        document_id="d1",
        content=evidence,
        title="政策",
        source_url="https://example.gov/1",
        score=0.9,
    )
    return VerificationInput(query="研发补助", answer=answer, cited_hits=(hit,))


@pytest.mark.asyncio
async def test_shadow_timeout_bounds_latency_of_cpu_bound_checks() -> None:
    gate = EvidenceSufficiencyGate()
    verifier = CompositeAnswerVerifier(LexicalAnswerVerifier(gate), checks=(_BlockingCheck(),))
    request = _request()
    primary = await LexicalAnswerVerifier(gate).verify(request)

    started = time.perf_counter()
    payload = await run_shadow_verifiers([verifier], request, primary, timeout_seconds=0.05)
    elapsed = time.perf_counter() - started

    assert elapsed < 0.3
    assert payload["results"][0]["error"].startswith("TimeoutError")
    assert payload["results"][0]["accepted"] is None


@pytest.mark.asyncio
async def test_event_loop_keeps_serving_while_shadow_checks_run() -> None:
    gate = EvidenceSufficiencyGate()
    verifier = CompositeAnswerVerifier(LexicalAnswerVerifier(gate), checks=(_BlockingCheck(),))
    ticks = 0

    async def other_request() -> None:
        nonlocal ticks
        for _ in range(10):
            await asyncio.sleep(0.01)
            ticks += 1

    await asyncio.gather(verifier.verify(_request()), other_request())
    assert ticks == 10


@pytest.mark.asyncio
async def test_oversized_input_is_skipped_not_verified() -> None:
    gate = EvidenceSufficiencyGate()
    verifier = CompositeAnswerVerifier(LexicalAnswerVerifier(gate), checks=(_BlockingCheck(),))
    request = _request(answer="甲" * 200, evidence="乙" * 200)
    primary = await LexicalAnswerVerifier(gate).verify(request)

    started = time.perf_counter()
    payload = await run_shadow_verifiers(
        [verifier], request, primary, timeout_seconds=1.0, max_input_chars=100
    )
    assert time.perf_counter() - started < 0.1
    assert payload["skipped"] == "input_too_large"
    assert payload["results"] == []
    assert payload["primary"]["accepted"] == primary.accepted


def test_memoized_rule_helpers_return_immutable_values() -> None:
    clause = "企业不得重复申请补助"
    assert isinstance(rules._clauses(clause + "，另行规定。"), tuple)
    assert isinstance(rules._content_bigrams(clause), frozenset)
    assert isinstance(rules._bindings("市财政局负责拨付资金"), tuple)
    assert isinstance(rules.numeric_mentions("补助不超过50万元"), tuple)
