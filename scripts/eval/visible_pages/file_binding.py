"""Offline replay only. The dispatcher and the two index readers are simulated."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

from physical import SCALES, Record, contract, inspect, stamp


@dataclass(frozen=True)
class Dispatch:
    source_id: int
    source_name: str
    document_id: str
    version: int
    attachment_id: int
    filename: str
    generation: int
    original: str
    count: int
    canonical: bool


@dataclass(frozen=True)
class Registration:
    """A retained independent copy, never loaded from a search candidate."""

    identity: Dispatch
    receipt: str
    diagnostics: str


@dataclass(frozen=True)
class Read:
    """The synthetic authority must supply all fields, including both index pins."""

    current: Registration
    lexical: str
    vector: str
    authorized: bool
    evidence_ok: bool


def _valid(key: Dispatch) -> bool:
    if type(key) is not Dispatch or type(key.canonical) is not bool:
        return False
    numbers = (key.source_id, key.version, key.attachment_id, key.generation, key.count)
    if not all(type(i) is int and 0 < i <= 2**63 - 1 for i in numbers):
        return False
    fields = (key.source_name, key.document_id, key.filename)
    if not all(
        type(s) is str and s.isprintable() and 1 <= len(s) <= 512 and s == s.strip()
        for s in fields
    ):
        return False
    return (
        key.count <= 50
        and type(key.original) is str
        and bool(re.fullmatch("[0-9a-f]{64}", key.original))
    )


def _ticket(key: Dispatch) -> bytes:
    return b"file-trial-1/" + json.dumps(
        asdict(key), ensure_ascii=True, separators=(",", ":"), sort_keys=True
    ).encode("ascii")


def _diagnostics(record: Record) -> str:
    # The ordered text slots are already pinned by the v1 receipt. Preserve
    # diagnostics outside that format so a replay does not change #91.
    fields = (record.reasons, record.pixels, record.baseline_ocr)
    return stamp(json.dumps(fields, allow_nan=False, separators=(",", ":")).encode())


def _matches(key: Dispatch, raw: bytes) -> bool:
    return (
        _valid(key)
        and type(raw) is bytes
        and 0 < len(raw) <= 32 * 1024 * 1024
        and stamp(raw) == key.original
    )


def register(key: Dispatch, raw: bytes) -> tuple[Registration, Record]:
    """Run once per fixture generation, before preparing any search candidates."""
    if not _matches(key, raw):
        raise ValueError("dispatch")
    record = inspect(raw, key.count, ticket=_ticket(key), canonical=key.canonical)
    return Registration(key, record.source.receipt, _diagnostics(record)), record


def _raster(sample: tuple) -> bool:
    return (
        type(sample) is tuple
        and len(sample) == 3
        and type(sample[0]) is int
        and type(sample[1]) is int
        and type(sample[2]) is str
    )


def _frozen(record: Record, count: int) -> bool:
    # JSON encodes a list and tuple identically. Check immutability before
    # comparing the diagnostics digest and before constructing a visible answer.
    if any(
        type(items) is not tuple or len(items) != count
        for items in (record.pixels, record.reasons)
    ):
        return False
    if not all(type(reason) is str for reason in record.reasons):
        return False
    return all(
        type(slot) is tuple and len(slot) == len(SCALES) and all(map(_raster, slot))
        for slot in record.pixels
    )


def _bound(key: Dispatch, record: Record, active: Registration) -> bool:
    if type(active) is not Registration or not _valid(active.identity):
        return False
    if key != active.identity or type(record) is not Record:
        return False
    source = record.source
    return (
        type(source) is contract.Source
        and source.job == stamp(_ticket(key))
        and source.original == key.original
        and type(source.page_count) is int
        and source.page_count == key.count
        and source.receipt == active.receipt
        and _frozen(record, key.count)
        and active.diagnostics == _diagnostics(record)
    )


def replay(
    requested: Dispatch,
    raw: bytes,
    candidate: Record,
    authority: Read | None,
    request: contract.Request,
    quote: contract.Quote,
) -> contract.Visible | None:
    """Return only the authorized display projection. A lookup failure aborts."""
    if authority is None:
        raise LookupError("offline read failed")
    if type(authority) is not Read or authority.authorized is not True:
        return None
    if not _matches(requested, raw) or not _bound(
        requested, candidate, authority.current
    ):
        return None
    pin = authority.current.receipt
    pins = (pin, authority.lexical, authority.vector, quote.snapshot)
    if not all(type(value) is str and value == pin for value in pins):
        return None
    # Do not reuse the candidate's synthetic all-clear Trust object.
    trust = contract.Trust(
        pin,
        authority.lexical,
        authority.vector,
        authority.authorized,
        authority.evidence_ok,
    )
    return contract.decide(
        candidate.source, candidate.report, trust, request, quote
    ).visible
