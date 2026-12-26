"""Single-run resources and optional official-number ordering for offline ADA."""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections import Counter

from ada_isolated import IsolatedStore

_NUMBER = re.compile(r"[一-鿿]{2,20}〔[0-9]{4}〕[0-9]+号")


def compact(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


def unique_numbers(texts, documents):
    """Only unambiguous, complete metadata fields qualify. Never infer from labels."""
    owners = {}
    counts = Counter(texts)
    for text, row in zip(texts, documents, strict=True):
        number = compact(row.get("document_number") or "")
        if _NUMBER.fullmatch(number):
            owners.setdefault(number, []).append(text)
    return {
        rows[0]: number
        for number, rows in owners.items()
        if len(rows) == 1 and counts[rows[0]] == 1
    }


def promote(query, documents, results, numbers):
    """Stable partition after scoring every candidate. Keep original scores."""
    # A shorter issuer can be the suffix of another one. Consume each
    # occurrence once, preferring the longest known number at that position.
    alternatives = sorted(set(numbers.values()), key=len, reverse=True)
    pattern = "|".join(map(re.escape, alternatives))
    mentioned = set(re.findall(pattern, compact(query))) if pattern else set()

    def missing(hit):
        return numbers.get(documents[hit.index]) not in mentioned

    return sorted(results, key=missing)


class _Lease:
    def __init__(self, store):
        self.store = store
        self.returned = False

    def __getattr__(self, name):
        if self.returned:
            raise RuntimeError("expired lease")
        return getattr(self.store.client, name)

    async def close(self):
        if self.returned:
            raise RuntimeError("duplicate return")
        self.returned = True
        self.store.busy = False
        self.store.returns += 1


class SerialStore(IsolatedStore):
    """Only for a sequential comparison with an empty local Qdrant."""

    client = None
    busy = closed = False
    borrows = returns = 0

    def _client(self):
        if self.closed or self.busy or self.url != self._verified_url:
            raise RuntimeError("unavailable lease")
        if self.url != "http://127.0.0.1:16334" or self.api_key is not None:
            raise RuntimeError("local benchmark only")
        if self.client is None:
            self.client = super()._client()
            self.loop = asyncio.get_running_loop()
        if self.loop is not asyncio.get_running_loop():
            raise RuntimeError("wrong event loop")
        self.busy = True
        self.borrows += 1
        return _Lease(self)

    async def aclose(self):
        if self.closed:
            return
        self.closed = True
        if self.client is not None:
            task = asyncio.create_task(self.client.close())
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                while not task.done():
                    try:
                        await asyncio.wait({task})
                    except asyncio.CancelledError:
                        continue
                if not task.cancelled():
                    task.exception()
                raise
        if self.busy or self.borrows != self.returns:
            raise RuntimeError("outstanding lease")
