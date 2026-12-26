"""P01: probe the installed client with a fresh disposable local Qdrant."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import time
from importlib.metadata import version
from uuid import UUID

import httpx
from app.vector_store import QdrantVectorStore, VectorPoint
from qdrant_client.common.version_check import is_compatible


def docker(*args: str) -> str:
    return subprocess.check_output(
        ["docker", "--host=unix:///var/run/docker.sock", *args], text=True
    ).strip()


def ready(url: str) -> str:
    with httpx.Client(trust_env=False, timeout=1) as client:
        for _ in range(80):
            try:
                response = client.get(url)
                if response.is_success:
                    return response.json()["version"]
            except httpx.TransportError:
                pass
            time.sleep(0.25)
    raise TimeoutError("local Qdrant did not start")


def require(ok: bool, label: str) -> None:
    if not ok:
        raise RuntimeError(label)


async def restore_copy(url: str) -> QdrantVectorStore:
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=30) as api:
        snapshots = "/collections/p01_smoke/snapshots"
        result = await api.post(snapshots, params={"wait": "true"})
        name = result.raise_for_status().json()["result"]["name"]
        data = (await api.get(f"{snapshots}/{name}")).raise_for_status().content
        restored = await api.post(
            "/collections/p01_copy/snapshots/upload",
            params={"priority": "snapshot", "wait": "true"},
            files={"snapshot": ("demo.snapshot", data, "application/octet-stream")},
        )
        require(restored.raise_for_status().json()["result"] is True, "restore")
    return QdrantVectorStore(url=url, collection_name="p01_copy")


async def exercise(url: str) -> None:
    store = QdrantVectorStore(url=url, collection_name="p01_smoke")
    require(not await store.collection_exists(), "expected empty container")
    await store.ensure_collection(4)
    await store.ensure_collection(4)
    ids = [str(UUID(int=n)) for n in (1, 2)]
    points = [
        VectorPoint(
            point_id=key,
            vector=vec,
            document_id=f"doc-{i}",
            content=f"synthetic {i}",
            title="demo",
            source_url="https://example.invalid",
            payload={"region": "pilot", "document_version": i + 1},
        )
        for i, (key, vec) in enumerate(
            zip(ids, ([1.0, 0, 0, 0], [0, 1.0, 0, 0]), strict=True)
        )
    ]
    await store.upsert(points)
    await store.upsert(points)
    require(await store.count() == 2, "upsert idempotence")
    filters = {"region": "pilot", "document_version_gte": 2}
    require(await store.count(filters) == 1, "filtered count")
    payloads = await store.point_payloads(ids)
    require(all(payloads[k]["chunk_id"] == k for k in ids), "chunk identity")
    summaries = await store.list_point_summaries(page_size=1)
    require(
        [(p.point_id, p.document_version) for p in summaries] == list(zip(ids, (1, 2))),
        "scroll pagination",
    )
    hits = await store.search(points[0].vector, 2)
    require([h.chunk_id for h in hits] == ids, "cosine ordering")
    filtered = await store.search(points[0].vector, 2, filters)
    require([h.chunk_id for h in filtered] == ids[1:], "filtered search")
    copy = await restore_copy(url)
    await store.delete(ids)
    require(await store.count() == 0, "delete")
    require(await copy.count() == 2, "restored count")
    require(await copy.point_payloads(ids) == payloads, "restored payloads")
    after = await copy.search(points[0].vector, 2, filters)
    require([h.chunk_id for h in after] == ids[1:], "restored filtered search")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", choices=("1.14.1", "1.19.0"))
    target = parser.parse_args().server
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    image = f"qdrant/qdrant:v{target}"
    cid = docker(
        "run",
        "--pull=never",
        "--rm",
        "-d",
        "--publish",
        "127.0.0.1::6333",
        "--env",
        "QDRANT__TELEMETRY_DISABLED=true",
        image,
    )
    try:
        address = docker("port", cid, "6333/tcp")
        host, port = address.split(":")
        require(host == "127.0.0.1" and port.isdigit(), "expected loopback port")
        url = f"http://127.0.0.1:{int(port)}"
        server = ready(url)
        require(server == target, "unexpected server build")
        client = version("qdrant-client")
        compatible = is_compatible(client, server)
        asyncio.run(exercise(url))
        print(
            json.dumps(
                {
                    "image": docker("inspect", "-f", "{{.Image}}", cid),
                    "client": client,
                    "server": server,
                    "compatible": compatible,
                    "smoke": "pass",
                    "restore": "pass",
                }
            )
        )
        return 0 if compatible else 2
    finally:
        docker("stop", cid)


if __name__ == "__main__":
    raise SystemExit(main())
