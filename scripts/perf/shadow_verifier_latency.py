"""Offline latency of the lexical+rules-v0 shadow verifier versus input size.

Reproducible (fixed seed, synthetic Chinese-policy-style text); measures the
real verifier code on this machine's CPU. Answers whether the per-verifier
``asyncio.wait_for`` timeout bounds the added request latency: the verifier
is synchronous CPU work inside ``async def``, so it cannot be interrupted.

Usage: python scripts/perf/shadow_verifier_latency.py [--repeat 5] [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import platform
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.rag.evidence import EvidenceSufficiencyGate
from app.rag.verification import (
    CompositeAnswerVerifier,
    LexicalAnswerVerifier,
    VerificationInput,
    rules,
)
from app.rag.verification.shadow import run_shadow_verifiers
from app.retrieval.models import RetrievalHit


def _clear_caches() -> None:
    """Measure cold: every real request brings a new answer text."""

    for name in ("_clauses", "_content_bigrams", "_bindings", "numeric_mentions"):
        cached = getattr(rules, name, None)
        if hasattr(cached, "cache_clear"):
            cached.cache_clear()


_FRAGMENTS = (
    "符合条件的软件企业可申请研发费用补助",
    "补助金额不超过{n}万元",
    "申报截止日期为{y}年{m}月{d}日",
    "未取得高新技术企业认定的除外",
    "自{y}年{m}月{d}日起施行，有效期{k}年",
    "由市工业和信息化局负责受理",
    "企业应当在规定期限内提交申请材料",
    "不得重复享受同类扶持政策",
)


def _sentence(rng: random.Random) -> str:
    template = rng.choice(_FRAGMENTS)
    return template.format(
        n=rng.randint(1, 500),
        y=rng.randint(2018, 2026),
        m=rng.randint(1, 12),
        d=rng.randint(1, 28),
        k=rng.randint(1, 5),
    )


def _text(rng: random.Random, chars: int) -> str:
    parts: list[str] = []
    while sum(len(part) + 1 for part in parts) < chars:
        parts.append(_sentence(rng))
    return "。".join(parts)[:chars] + "。"


def _request(rng: random.Random, answer_chars: int, hits: int, hit_chars: int) -> VerificationInput:
    evidence = tuple(
        RetrievalHit(
            chunk_id=f"c{index}",
            document_id=f"d{index}",
            content=_text(rng, hit_chars),
            title=f"政策文件{index}",
            source_url=f"https://example.gov/{index}",
            score=0.5,
        )
        for index in range(hits)
    )
    return VerificationInput(
        query="软件企业研发补助怎么申请？", answer=_text(rng, answer_chars), cited_hits=evidence
    )


async def _measure(
    verifier: CompositeAnswerVerifier, request: VerificationInput, repeat: int, timeout_s: float
) -> dict[str, float]:
    direct: list[float] = []
    wrapped: list[float] = []
    for _ in range(repeat):
        _clear_caches()
        started = time.perf_counter()
        await verifier.verify(request)
        direct.append((time.perf_counter() - started) * 1000)
    primary = await verifier.base.verify(request)
    for _ in range(repeat):
        _clear_caches()
        started = time.perf_counter()
        await run_shadow_verifiers([verifier], request, primary, timeout_seconds=timeout_s)
        wrapped.append((time.perf_counter() - started) * 1000)
    return {
        "verify_median_ms": round(statistics.median(direct), 2),
        "verify_max_ms": round(max(direct), 2),
        "shadow_wrapper_median_ms": round(statistics.median(wrapped), 2),
        "shadow_wrapper_max_ms": round(max(wrapped), 2),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--timeout-ms", type=float, default=250.0)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    rng = random.Random(20261211)
    verifier = CompositeAnswerVerifier(LexicalAnswerVerifier(EvidenceSufficiencyGate()))
    grid = [(300, 5, 600), (1000, 8, 1000), (3000, 8, 2000), (8000, 10, 4000), (20000, 10, 8000)]
    rows = []
    for answer_chars, hits, hit_chars in grid:
        request = _request(rng, answer_chars, hits, hit_chars)
        row = {"answer_chars": answer_chars, "hits": hits, "hit_chars": hit_chars}
        row.update(await _measure(verifier, request, args.repeat, args.timeout_ms / 1000))
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False))
    payload = {
        "description": "lexical+rules-v0 shadow verifier latency, synthetic inputs, seed 20261211",
        "timeout_ms": args.timeout_ms,
        "python": platform.python_version(),
        "machine": platform.machine(),
        "processor": platform.processor() or "unknown",
        "cold_caches": True,
        "rows": rows,
    }
    if args.json:
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")


if __name__ == "__main__":
    asyncio.run(main())
