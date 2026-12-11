"""Offline BM25 search latency and memory benchmark (synthetic corpus).

Builds a fixed-seed synthetic Chinese-like corpus (Zipf-distributed CJK
characters, the tokenizer's unit), indexes it with app.bm25.BM25Index and
times ``search`` for a fixed query set. It also prints a digest of every
query's ranked (chunk_id, score) list so two code versions can be checked
for identical results, not just compared for speed.

Synthetic text says nothing about retrieval quality; the numbers are this
machine's CPU only. Usage (from the repository root):

    python scripts/perf/bm25_search_latency.py --sizes 2000 10000 30000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.bm25 import BM25Document, BM25Index

_ALPHABET = [chr(code) for code in range(0x4E00, 0x4E00 + 3000)]
_WEIGHTS = [1.0 / (rank + 1) for rank in range(len(_ALPHABET))]


def corpus(size: int, *, seed: int, chunk_chars: int) -> list[BM25Document]:
    rng = random.Random(seed)
    documents = []
    for index in range(size):
        text = "".join(rng.choices(_ALPHABET, weights=_WEIGHTS, k=chunk_chars))
        documents.append(
            BM25Document(
                chunk_id=f"chunk-{index:06d}",
                document_id=f"doc-{index // 8:05d}",
                title=f"标题{index % 97}",
                content=text,
                source_url=f"https://example.invalid/{index // 8}",
                metadata={"region": "全国" if index % 3 else "四川"},
            )
        )
    return documents


def queries(documents: list[BM25Document], *, count: int, seed: int) -> list[str]:
    rng = random.Random(seed + 1)
    picked = []
    for _ in range(count):
        content = rng.choice(documents).content
        start = rng.randrange(0, len(content) - 16)
        picked.append(content[start : start + rng.randint(6, 16)])
    return picked


def measure(size: int, *, seed: int, chunk_chars: int, query_count: int, top_k: int) -> dict:
    documents = corpus(size, seed=seed, chunk_chars=chunk_chars)
    query_set = queries(documents, count=query_count, seed=seed)
    builds = []
    for _ in range(3):
        started = time.perf_counter()
        index = BM25Index()
        index.rebuild(documents)
        builds.append(time.perf_counter() - started)
    build_seconds = statistics.median(builds)
    # Memory on a separate build: tracemalloc slows allocation several-fold,
    # so it must not run while the build is timed.
    tracemalloc.start()
    traced = BM25Index()
    traced.rebuild(documents)
    retained, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    del traced

    digest = hashlib.sha256()
    timings: dict[str, list[float]] = {"unfiltered": [], "filtered": []}
    for label, filters in (("unfiltered", None), ("filtered", {"region": "四川"})):
        index.search(query_set[0], top_k, filters)  # warm-up
        for query in query_set:
            started = time.perf_counter()
            hits = index.search(query, top_k, filters)
            timings[label].append((time.perf_counter() - started) * 1000)
            for hit in hits:
                digest.update(f"{label}|{query}|{hit.chunk_id}|{hit.score!r}\n".encode())

    def summary(values: list[float]) -> dict[str, float]:
        ordered = sorted(values)
        return {
            "median_ms": round(statistics.median(ordered), 3),
            "p95_ms": round(ordered[int(0.95 * (len(ordered) - 1))], 3),
            "max_ms": round(ordered[-1], 3),
        }

    return {
        "chunks": size,
        "chunk_chars": chunk_chars,
        "queries": query_count,
        "top_k": top_k,
        "build_seconds_median_of_3": round(build_seconds, 3),
        "build_peak_traced_mb": round(peak / 2**20, 1),
        "retained_traced_mb": round(retained / 2**20, 1),
        "search": {label: summary(values) for label, values in timings.items()},
        "result_digest": digest.hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=int, nargs="+", default=[2000, 10000])
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--chunk-chars", type=int, default=400)
    parser.add_argument("--queries", type=int, default=60)
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument("--label", default="")
    args = parser.parse_args()
    results = [
        measure(
            size,
            seed=args.seed,
            chunk_chars=args.chunk_chars,
            query_count=args.queries,
            top_k=args.top_k,
        )
        for size in args.sizes
    ]
    print(json.dumps({"label": args.label, "seed": args.seed, "runs": results}, indent=2))


if __name__ == "__main__":
    main()
