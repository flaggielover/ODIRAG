"""Local P01 drill. Fresh synthetic PostgreSQL and two disposable Qdrant instances."""

import asyncio
import hashlib
import json
import os
import secrets
import subprocess
from contextlib import ExitStack, chdir, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from app.config import Settings
from app.corpus import check_consistency, database_manifest
from app.database.session import DatabaseManager
from app.repositories.indexing import IndexRepository
from app.runtime import build_application_runtime
from qdrant_compat import docker, ready, require
from seed_demo import _seed

QUERIES = ("软件企业研发投入支持措施", "研发补助最高多少万元？", "成都企业申请条件")
STAGES = ("bm25", "vector", "fusion", "rerank", "final")


@contextmanager
def temporary_server(image, port, *options):
    cid = docker(
        "run", "--pull=never", "--rm", "-d", "-p", f"127.0.0.1::{port}", *options, image
    )
    try:
        host, assigned = docker("port", cid, f"{port}/tcp").split(":")
        require(host == "127.0.0.1" and assigned.isdigit(), "nonlocal binding")
        yield cid, f"{host}:{assigned}"
    finally:
        docker("stop", cid)


async def measure():
    settings = Settings(bootstrap_admin=False)
    db = DatabaseManager(settings)
    runtime = build_application_runtime(settings)
    try:
        async with db.session_factory() as session:
            records = await IndexRepository(session).list_indexed_chunks()
            expected = database_manifest(
                records,
                embedding=runtime.embedding_spec,
                chunking_signature=runtime.chunking_signature,
            )
            loaded = runtime.bm25_index.manifest()
            points = await runtime.vector_store.list_point_summaries(page_size=2)
            report = check_consistency(
                expected,
                bm25=loaded,
                vector_points=points,
                expected_embedding=runtime.embedding_spec,
            )
            require(report.as_dict()["status"] == "consistent", "incomplete index")
            require(len(points) == expected.chunk_count > 0, "point count")
            require(loaded == expected, "snapshot metadata")
            engine = runtime.retrieval_engine(session)
            traces = []
            for query in QUERIES:
                result = await engine.search(query)
                row = {}
                for stage in STAGES:
                    hits = getattr(result, stage + "_results")
                    require(bool(hits), f"empty stage: {stage}")
                    row[stage] = [
                        (
                            hit.document_id,
                            hit.chunk_id,
                            hit.content,
                            hit.title,
                            hit.source_url,
                        )
                        for hit in hits
                    ]
                traces.append(row)
            digest = hashlib.sha256(
                json.dumps(traces, sort_keys=True).encode()
            ).hexdigest()
            return {
                "manifest": expected.fingerprint,
                "points": len(points),
                "ordered_hits": digest,
            }
    finally:
        await runtime.close()
        await db.dispose()


def restore(pg):
    def run(*args):
        docker("exec", pg, *args)

    dump = "/tmp/demo.dump"
    run("pg_dump", "-U", "postgres", "-Fc", "-f", dump, "postgres")
    run("createdb", "-U", "postgres", "recovered")
    run("pg_restore", "-U", "postgres", "-e", "-d", "recovered", dump)


async def main():
    # Dedicated CLI process. Never inherit application URLs, models or credentials.
    for key in list(os.environ):
        if key.startswith("ODIRAG_"):
            del os.environ[key]
    os.environ.update(
        POSTGRES_PASSWORD=secrets.token_hex(24),
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
        ODIRAG_EMBEDDING_PROVIDER="deterministic",
        ODIRAG_EMBEDDING_DIMENSIONS="64",
        ODIRAG_EMBEDDING_VERSION="dr-demo-v1",
        ODIRAG_EMBEDDING_CACHE_PROVIDER="memory",
        ODIRAG_RERANK_PROVIDER="deterministic",
        ODIRAG_ANSWER_PROVIDER="extractive",
        ODIRAG_VECTOR_STORE_PROVIDER="qdrant",
        ODIRAG_QDRANT_COLLECTION="p01_rebuild",
    )
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(chdir(root))  # Settings must not read a developer's .env.
        pg, address = stack.enter_context(
            temporary_server("postgres:16", 5432, "-e", "POSTGRES_PASSWORD")
        )
        for _ in range(60):
            try:
                docker("exec", pg, "pg_isready", "-h", "127.0.0.1", "-U", "postgres")
                break
            except subprocess.CalledProcessError:
                await asyncio.sleep(0.5)
        else:
            raise TimeoutError("PostgreSQL startup")
        url = (
            f"postgresql+asyncpg://postgres:{os.environ['POSTGRES_PASSWORD']}@{address}"
        )
        servers = {}
        for version in ("1.14.1", "1.19.0"):
            _, host = stack.enter_context(
                temporary_server(
                    "qdrant/qdrant:v" + version,
                    6333,
                    "-e",
                    "QDRANT__TELEMETRY_DISABLED=true",
                )
            )
            servers[version] = "http://" + host
            require(ready(servers[version]) == version, "wrong version")
        observations = []
        for stage, version in (
            ("before", "1.14.1"),
            ("restored", "1.19.0"),
            ("return", "1.14.1"),
        ):
            os.environ["ODIRAG_QDRANT_URL"] = servers[version]
            os.environ["ODIRAG_BM25_SNAPSHOT_PATH"] = str(root / version / "bm25.json")
            if stage == "restored":
                restore(pg)
            dbname = "recovered" if stage == "restored" else "postgres"
            os.environ["ODIRAG_DATABASE_URL"] = url + "/" + dbname
            if stage == "restored":
                restored = DatabaseManager(Settings(bootstrap_admin=False))
                try:
                    async with restored.session_factory() as session:
                        rows = await IndexRepository(session).list_indexed_chunks()
                    require(
                        len(rows) == observations[0]["points"],
                        "restore lost SQL records",
                    )
                finally:
                    await restored.dispose()
                require(
                    not Path(os.environ["ODIRAG_BM25_SNAPSHOT_PATH"]).exists(),
                    "stale BM25",
                )
            if stage != "return":
                await _seed(os.environ["ODIRAG_DATABASE_URL"], index=True)
            observations.append(await measure())
            print(stage, version, observations[-1])
        require(
            observations[0] == observations[1] == observations[2], "replay mismatch"
        )


if __name__ == "__main__":
    asyncio.run(main())
