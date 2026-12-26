"""Public synthetic smoke test only. Start an empty disposable Qdrant on loopback."""

import asyncio
import json
import sys
import uuid
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

import httpx
from qdrant_client import AsyncQdrantClient
from qdrant_client.common.version_check import is_compatible

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.bm25 import BM25Document, BM25Index
from app.embedding import DeterministicEmbeddingProvider
from app.rerank import DeterministicRerankProvider
from app.retrieval import RetrievalEngine
from app.retrieval.shadow_evaluation import compare
from app.vector_store import QdrantVectorStore, VectorPoint


class IsolatedStore(QdrantVectorStore):
    """One cancellable compatibility check for a single disposable instance."""

    _verified_url: str | None = None

    async def verify_server(self) -> None:
        self._verified_url = None
        url = self.url
        async with asyncio.timeout(0.4), httpx.AsyncClient(trust_env=False) as client:
            response = await client.get(url)
            response.raise_for_status()
            body = response.json()
        server = body.get("version") if isinstance(body, dict) else None
        if not isinstance(server, str) or not is_compatible(
            version("qdrant-client"), server
        ):
            raise ValueError("Missing or incompatible Qdrant version")
        self._verified_url = url

    def _client(self) -> AsyncQdrantClient:
        if self._verified_url is None or self.url != self._verified_url:
            raise RuntimeError("Verify the isolated Qdrant instance before use")
        # The default check starts a daemon thread outside the query deadline.
        return AsyncQdrantClient(
            url=self.url, check_compatibility=False, trust_env=False
        )


async def main():
    store = IsolatedStore(
        url="http://127.0.0.1:16333", collection_name=f"isolated_{uuid.uuid4().hex}"
    )
    await store.verify_server()
    embedding = DeterministicEmbeddingProvider(dimensions=32)
    bm25 = BM25Index()
    points = []
    documents = []
    texts = ["港口改造补助每户五万元。", "渡运许可须在六月前办理。"] + [
        f"第{i}片区水利养护计划另行公布。" for i in range(72)
    ]
    for i, content in enumerate(texts):
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"https://example.org/fixture/{i}"))
        title = f"项目{i}规定"
        documents.append(
            BM25Document(key, str(i), title, content, "https://example.org", {})
        )
        points.append(
            VectorPoint(
                key,
                await embedding.embed_query(content),
                str(i),
                content,
                title,
                "https://example.org",
                {},
            )
        )
    bm25.rebuild(documents)
    await store.ensure_collection(32)
    await store.upsert(points)
    engine = RetrievalEngine(
        bm25_index=bm25,
        embedding_provider=embedding,
        vector_store=store,
        rerank_provider=DeterministicRerankProvider(),
    )
    for query, count in [
        ("港口改造补助是多少？", 1),
        ("港口改造补助是多少？渡运许可何时办理？", 2),
    ]:
        required = frozenset(p.point_id for p in points[:count])
        for reverse in (False, True):
            for row in await compare(engine, query, required, reverse=reverse):
                print(
                    json.dumps(
                        {
                            "fixture": "synthetic",
                            "required": count,
                            "reverse": reverse,
                            **asdict(row),
                        }
                    )
                )


if __name__ == "__main__":
    asyncio.run(main())
