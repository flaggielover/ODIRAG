"""Run the independent API matrix on a local, disposable stack.
Arguments: backend checkout path and JSON output path. Never target a shared database.
"""

import argparse
import asyncio
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import uuid
from urllib.parse import urlsplit

import httpx
import psycopg
from sqlalchemy import delete


def write_results(path, rows):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(rows, stream, ensure_ascii=False)


def prepare(root, output):
    # Import the application from the selected archive and use the same fixed
    # cases and scorer across all revisions.
    sys.path.insert(0, str(root.resolve()))
    sys.path.append(
        str(pathlib.Path(__file__).resolve().parents[2] / "backend/tests/integration")
    )
    if output.exists():
        raise FileExistsError(output)


async def main(root, output):
    from test_answer_requirements import CASES, replay

    from app.config import Settings
    from app.main import create_app
    from app.models import Chunk, DataLineage, Document, DocumentVersion, Source

    if not pathlib.Path(sys.modules["app"].__file__).is_relative_to(root):
        raise ValueError("Application was not loaded from requested checkout")
    run = "qa_" + uuid.uuid4().hex[:10]
    url = os.environ["ODIRAG_DATABASE_URL"]

    settings = Settings(
        database_url=url.rsplit("/", 1)[0] + "/" + run,
        auto_create_schema=True,
        bm25_snapshot_path=str(pathlib.Path(tempfile.gettempdir()) / (run + ".json")),
        qdrant_collection=run,
        log_level="ERROR",
        environment="test",
    )
    if not all(
        urlsplit(endpoint).hostname == "127.0.0.1" and not urlsplit(endpoint).query
        for endpoint in (url, settings.qdrant_url, settings.embedding_base_url)
    ):
        raise ValueError("Only local IPv4 loopback test services are accepted")
    if (
        settings.answer_provider,
        settings.rerank_provider,
        settings.embedding_provider,
        settings.embedding_cache_provider,
        settings.vector_store_provider,
    ) != ("extractive", "none", "remote", "memory", "qdrant"):
        raise ValueError(
            "Expected local embedding + Qdrant, in-memory cache, no reranker, extractive answers"
        )
    with psycopg.connect(url.replace("+asyncpg", ""), autocommit=True) as conn:
        conn.execute("CREATE DATABASE " + run)
    app = create_app(settings)
    out = []
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = {
            "Authorization": "Bearer "
            + (
                await client.post(
                    "/api/auth/login",
                    json={
                        "username": "admin",
                        "password": os.environ["ODIRAG_ADMIN_PASSWORD"],
                    },
                )
            ).json()["access_token"]
        }
        for name, (_corpus, query, expected) in CASES.items():
            result, trace, docs, passages = await replay(app, client, headers, name)
            rt = app.state.runtime
            async with httpx.AsyncClient() as qdrant:
                payloads = (
                    await qdrant.post(
                        settings.qdrant_url + "/collections/" + run + "/points/scroll",
                        json={"limit": 100, "with_payload": True},
                    )
                ).json()["result"]["points"]
            assert len(passages) == rt.bm25_index.document_count == len(payloads)
            for p in payloads:
                doc, body = passages[p["id"]]
                assert (
                    p["payload"]["document_id"] == doc
                    and p["payload"]["content"] == body
                    and rt.bm25_index.content_hash(p["id"])
                    == hashlib.sha256(body.encode()).hexdigest()
                )
            citations = result["citations"]
            answered = not result["refusal"]
            complete = bool(
                expected
                and answered
                and all(f in result["answer"] for fields in expected for f in fields)
            )
            cited = bool(
                expected
                and answered
                and {x["document_id"] for x in citations}
                == {
                    d.document_id
                    for d, fields in zip(docs, expected, strict=True)
                    if fields
                }
                and all(
                    any(
                        x["document_id"] == d.document_id
                        and f in x["quote"]
                        and x["quote"] in " ".join(passages[x["chunk_id"]][1].split())
                        for x in citations
                    )
                    for d, fields in zip(docs, expected, strict=True)
                    for f in fields
                )
            )
            correct = bool(
                expected
                and answered
                and all(
                    any(
                        x["document_id"] == d.document_id
                        and fields
                        and x["quote"] in result["answer"]
                        and any(f in x["quote"] for f in fields)
                        for d, fields in zip(docs, expected, strict=True)
                    )
                    for x in citations
                )
                and (
                    name not in {"paired_events", "two_events"}
                    or "2025年" not in result["answer"]
                )
            )
            passed = (
                (correct and complete and cited)
                if expected
                else not answered and not citations
            )
            print(name, passed, result["answer"][:120], flush=True)
            out.append(
                dict(
                    case=name,
                    query=query,
                    should_refuse=expected is None,
                    answered=answered,
                    correct=correct if answered else None,
                    complete=complete if answered else None,
                    cited=cited if answered else None,
                    passed=passed,
                    response=result,
                    trace=trace,
                )
            )
            await rt.vector_store.delete(list(passages))
            async with app.state.database.session_factory() as s:
                for table in [DataLineage, Chunk, DocumentVersion, Document, Source]:
                    await s.execute(delete(table))
                await s.commit()
    await asyncio.to_thread(write_results, output, out)
    print(
        f"Passed {sum(x['passed'] for x in out)}/{len(out)}. Disposable namespace {run}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backend", type=pathlib.Path)
    parser.add_argument("output", type=pathlib.Path)
    args = parser.parse_args()
    prepare(args.backend, args.output)
    asyncio.run(main(args.backend.resolve(), args.output))
