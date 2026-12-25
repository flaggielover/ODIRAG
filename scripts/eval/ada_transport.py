"""Optional read-only gRPC path for the disposable MaxSim benchmark."""

import asyncio
import json
import re
import sys
from contextlib import asynccontextmanager

from ada_directory import SerialStore
from qdrant_client import AsyncQdrantClient

_LOCAL = "http://127.0.0.1:16334"


class _Queries:
    """The second endpoint never receives administrative or write operations."""

    def __init__(self, collection):
        self.collection = collection
        self.client = AsyncQdrantClient(
            url=_LOCAL,
            grpc_port=16336,
            prefer_grpc=True,
            grpc_options={"grpc.enable_http_proxy": 0},
            trust_env=False,
            check_compatibility=False,
        )

    async def verify(self):
        # The HTTP writer just created one random collection on an empty node.
        async with asyncio.timeout(0.4):
            listing = await self.client.get_collections()
        if [entry.name for entry in listing.collections] != [self.collection]:
            raise ValueError("unexpected gRPC instance")

    async def query_points(self, *, collection_name, **kwargs):
        if collection_name != self.collection:
            raise ValueError("unexpected query target")
        return await self.client.query_points(collection_name=collection_name, **kwargs)

    async def close(self):
        await self.client.close()


@asynccontextmanager
async def query_store(writer, enabled):
    if not enabled:
        yield writer
        return
    name = writer.collection_name
    if (
        not isinstance(writer, SerialStore)
        or writer.closed
        or writer.busy
        or writer.url != _LOCAL
        or writer._verified_url != _LOCAL
        or writer.api_key is not None
        or not re.fullmatch(r"isolated_[0-9a-f]{32}", name)
    ):
        raise ValueError("requires verified disposable serial writer")
    reader = SerialStore(url=_LOCAL, collection_name=name)
    await reader.verify_server()
    reader.loop = asyncio.get_running_loop()
    reader.client = _Queries(name)
    try:
        await reader.client.verify()
        yield reader
    finally:
        await reader.aclose()
        print(
            json.dumps(
                {
                    "transport": "grpc",
                    "closed": reader.closed,
                    "borrows": reader.borrows,
                    "returns": reader.returns,
                }
            ),
            file=sys.stderr,
        )
