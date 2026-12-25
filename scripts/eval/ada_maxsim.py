"""Offline directory experiment. Requires an empty disposable Qdrant on loopback."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import uuid
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

import httpx
from ada_directory import SerialStore, promote, unique_numbers
from ada_isolated import IsolatedStore
from ada_transport import query_store
from app.bm25 import BM25Document, BM25Index
from app.rerank import RerankResult
from app.retrieval import RetrievalEngine
from app.retrieval.shadow_evaluation import compare
from app.vector_store import VectorPoint

DATA = Path(__file__).resolve().parents[2] / "data/evaluation/v2"
URL = "http://127.0.0.1:16334"
WEIGHTS = "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc"
TOKENIZER = "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"


def checked(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"incorrect revision: {path.name}")
    return data


async def serial_call(function, *args):
    # A cancelled asyncio wrapper cannot stop the native thread. Drain it
    # before releasing the per-sample resources, even on a second cancel.
    job = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        while not job.done():
            try:
                await asyncio.wait({job})
            except asyncio.CancelledError:
                continue
        if not job.cancelled():
            job.exception()
        raise


class LocalEncoder:
    provider_name = "onnxruntime-cpu"
    model_name = "bge-small-zh-v1.5"

    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_buffer(
            checked(folder / "tokenizer.json", TOKENIZER)
        )
        self.tokenizer.no_truncation()
        self.tokenizer.enable_padding(
            pad_id=self.tokenizer.token_to_id("[PAD]"), pad_token="[PAD]"
        )
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            checked(folder / "model_quantized.onnx", WEIGHTS),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )

    def encode(self, texts):
        import numpy as np

        rows = self.tokenizer.encode_batch(texts)
        if not rows or len(rows[0].ids) > 512:
            raise ValueError("empty batch or oversized input")
        names = {
            "input_ids": "ids",
            "attention_mask": "attention_mask",
            "token_type_ids": "type_ids",
        }
        inputs = {
            x.name: np.asarray(
                [getattr(r, names[x.name]) for r in rows], dtype=np.int64
            )
            for x in self.session.get_inputs()
        }
        hidden = self.session.run(None, inputs)[0]
        if (
            hidden.shape != (len(rows), len(rows[0].ids), 512)
            or not np.isfinite(hidden).all()
        ):
            raise ValueError("invalid token features")
        cls = unit(hidden[:, 0, :]).tolist()
        features = []
        for states, row in zip(hidden, rows, strict=True):
            keep = np.asarray(row.attention_mask, dtype=bool) & ~np.asarray(
                row.special_tokens_mask, dtype=bool
            )
            features.append(unit(states[keep]))
        return cls, features

    async def embed_query(self, text):
        vectors, _ = await serial_call(
            self.encode, ["为这个句子生成表示以用于检索相关文章：" + text]
        )
        return vectors[0]


def unit(matrix):
    import numpy as np

    norm = np.linalg.norm(matrix, axis=1, keepdims=True)
    if not len(matrix) or not np.isfinite(norm).all() or (norm <= 0).any():
        raise ValueError("empty or invalid token")
    return matrix / norm


class MaxSim:
    provider_name = "offline-cpu"
    model_name = "bge-small-zh-v1.5-token-maxsim"

    def __init__(self, encoder, documents, features):
        self.encoder = encoder
        self.numbers = {}
        self.index = dict(zip(documents, features, strict=True))

    def _rank(self, query, documents, top_k):
        _, (tokens,) = self.encoder.encode([query])
        scores = []
        for i, doc in enumerate(documents):
            similarity = tokens @ self.index[doc].T
            score = float(similarity.max(axis=1).mean())
            scores.append(RerankResult(i, score))
        ranked = sorted(scores, key=lambda r: (-r.score, r.index))
        if self.numbers:
            ranked = promote(query, documents, ranked, self.numbers)
        return ranked[:top_k]

    async def rerank(self, query, documents, top_k):
        if not 1 <= top_k <= len(documents) <= 60:
            raise ValueError("invalid candidate count")
        if any(doc not in self.index for doc in documents):
            raise ValueError("candidate outside indexed snapshot")
        return await serial_call(self._rank, query, documents, top_k)


def rows(name, digest):
    return list(map(json.loads, checked(DATA / name, digest).splitlines()))


async def run(folder, *, reuse=False, identifiers=False, grpc_read=False):
    if grpc_read and not reuse:
        raise ValueError("--grpc-read requires --reuse")
    kind = SerialStore if reuse else IsolatedStore
    store = kind(url=URL, collection_name="isolated_" + uuid.uuid4().hex)
    try:
        await _experiment(folder, store, identifiers, grpc_read)
    finally:
        if reuse:
            await store.aclose()
            print(
                json.dumps(
                    {
                        "closed": store.closed,
                        "borrows": store.borrows,
                        "returns": store.returns,
                    }
                ),
                file=sys.stderr,
            )


async def _experiment(folder, store, identifiers, grpc_read):
    docs = rows(
        "candidate_corpus_v1/documents.metadata.jsonl",
        "d5a16aa1349657371112b17f070ded8e73d85334e06f9509c5308e162be9101f",
    )
    items = rows(
        "candidate_v1_1/items.jsonl",
        "7214c6a302dc7f713524f4c5969b2bf76fe1f000cde4cbb764203d8d0f736229",
    )
    keys = {d["document_id"] for d in docs}
    untitled = {d["document_id"] for d in docs if not d.get("title")}
    texts = [
        " ".join(
            str(d[k])
            for k in ("title", "document_number", "region", "document_kind")
            if d.get(k)
        )
        for d in docs
    ]
    await store.verify_server()
    async with httpx.AsyncClient(trust_env=False, timeout=0.4) as client:
        response = await client.get(URL + "/collections")
        if response.raise_for_status().json()["result"]["collections"] != []:
            raise ValueError("requires an empty disposable instance")
    started = perf_counter()
    embed = LocalEncoder(folder)
    vectors, features = embed.encode(texts)
    rank = MaxSim(embed, texts, features)
    if identifiers:
        rank.numbers = unique_numbers(texts, docs)
    print(
        json.dumps(
            {
                "setup_ms": 1000 * (perf_counter() - started),
                "token_bytes": sum(x.nbytes for x in rank.index.values()),
                "documents": len(docs),
                "ranker": rank.model_name,
                "identifiers": identifiers,
                "reuse": isinstance(store, SerialStore),
            }
        ),
        file=sys.stderr,
    )
    index = BM25Index()
    lexical = []
    points = []
    for d, body, vec in zip(docs, texts, vectors, strict=True):
        key = d["document_id"]
        common = (
            d.get("title", ""),
            "https://example.org",
            {"region": d["region"], "publish_date": d.get("published_on")},
        )
        lexical.append(BM25Document(key, key, common[0], body, *common[1:]))
        points.append(VectorPoint(key, vec, key, body, *common))
    index.rebuild(lexical)
    await store.ensure_collection(512)
    await store.upsert(points)
    async with query_store(store, grpc_read) as reader:
        await _measure(items, keys, untitled, index, embed, reader, rank)


async def _measure(items, keys, untitled, index, embed, store, rank):
    engine = RetrievalEngine(
        bm25_index=index,
        embedding_provider=embed,
        vector_store=store,
        rerank_provider=rank,
    )
    for n, item in enumerate(items):
        need = frozenset(t["document_id"] for t in item.get("evidence_spans", []))
        if not need <= keys or bool(need) != (item["expected_behavior"] != "refuse"):
            raise ValueError("inconsistent labels")
        if not need:
            continue
        for reverse in (bool(n % 2), not bool(n % 2)):
            results = await compare(engine, item["question"], need, reverse=reverse)
            print(
                json.dumps(
                    {
                        "id": item["item_id"],
                        "reverse": reverse,
                        "target_count": len(need),
                        "missing_title": len(need & untitled),
                        "rows": [asdict(r) for r in results],
                    }
                ),
                flush=True,
            )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    cli.add_argument("--reuse", action="store_true")
    cli.add_argument("--identifiers", action="store_true")
    cli.add_argument("--grpc-read", action="store_true")
    args = cli.parse_args()
    asyncio.run(
        run(
            args.folder,
            reuse=args.reuse,
            identifiers=args.identifiers,
            grpc_read=args.grpc_read,
        )
    )
