"""Synthetic dispatch observer, never imported by the application."""

import os
from dataclasses import dataclass, replace
from hashlib import sha256

import pymupdf
import pytest
from app.models import Chunk
from app.ocr import OcrResult
from sqlalchemy import select
from tests.integration.replay_ocr_pages import (
    LEFT,
    QUERY,
    Case,
    Provider,
    _parse,
    _rebuild,
    _request,
    _seed,
    _unbound,
    _write_pdf,
)
from tests.integration.replay_receipt import ORIGINAL, REMOVED, REVISED

MODE = os.environ["PAGE_OBSERVER"]
assert MODE in ("plain", "dispatch", "witness")
CASES = {
    "ok": REVISED,
    "ok-duplicates": (LEFT, LEFT, QUERY),
    "same-replay": ORIGINAL,
    "moved-replay": REVISED,
    "removed-replay": REMOVED,
    "foreign-attachment": ORIGINAL,
    "old-version": ORIGINAL,
    "swap-equal": (LEFT, LEFT, QUERY),
    "change-raster": REVISED,
    "bad-count": REVISED,
    "tamper-after-worker": REVISED,
    "worker-misreads": REVISED,
    "worker-stale-text": REMOVED,
}


def digest(b):
    return sha256(b).hexdigest()


@dataclass(frozen=True)
class Ticket:
    attachment: int
    revision: int
    job: str
    original: str
    pages: tuple[tuple[int, str], ...]


def dispatch(path, aid, version, task):
    raw = path.read_bytes()
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        pages = tuple((i, digest(p.get_pixmap().samples)) for i, p in enumerate(pdf, 1))
    return Ticket(aid, version, task, digest(raw), pages)


class Observer(Provider):
    """Simulates an immutable worker record acquired outside the return channel."""

    async def recognize(self, content, **kwargs):
        result = await super().recognize(content, **kwargs)
        if MODE == "plain":
            return result
        valid = (
            self.request == self.returned
            and self.request.original == digest(content)
            and self.saved == result
            and len(result.pages) == len(self.request.pages)
        )
        # An independent transcription only exists for these authored controls.
        if MODE == "witness":
            valid = valid and result.pages == self.transcript
        if not valid:
            return OcrResult("", status="failed", error_code="receipt_mismatch")
        return result


def deliver(observer, name, old, archived):
    ticket = observer.request
    if name.endswith("-replay"):
        ticket = old
        observer.response = archived
    elif name == "foreign-attachment":
        ticket = replace(ticket, attachment=-1)
    elif name == "old-version":
        ticket = replace(ticket, revision=1)
    elif name == "swap-equal":
        first, second, last = ticket.pages
        assert first[1] == second[1]
        ticket = replace(ticket, pages=(second, first, last))
    elif name == "change-raster":
        ticket = replace(ticket, pages=tuple((n, "0" * 64) for n, _ in ticket.pages))
    elif name == "bad-count":
        ticket = replace(ticket, pages=ticket.pages[:-1])
    elif name.startswith("worker-"):
        observer.response = archived
    observer.returned = ticket
    observer.saved = observer.response
    if name == "tamper-after-worker":
        observer.response = archived


@pytest.mark.parametrize("name", list(CASES))
async def test_stale_job_is_unusable_until_recovery(
    app, client, auth_headers, tmp_path, name
):
    path = tmp_path / "A.pdf"
    case = Case(ORIGINAL, ORIGINAL)
    _write_pdf(path, case)
    doc, aid = await _seed(app, client, auth_headers)
    first = Provider(path, case)
    old = dispatch(path, aid, 1, "A")
    assert await _parse(app, aid, path, first) == ("parsed", "success", 3)
    await _rebuild(client, auth_headers, doc)
    assert (await _request(client, auth_headers, "chat"))["citations"]

    labels = CASES[name]
    case = Case(labels, labels)
    if labels != ORIGINAL:
        path = tmp_path / "B.pdf"
        _write_pdf(path, case)
    observer = Observer(path, case)
    observer.request = dispatch(path, aid, 2, "B")
    observer.transcript = labels
    deliver(observer, name, old, first.response)
    parsed = await _parse(app, aid, path, observer)
    before = await _request(client, auth_headers, "chat")
    await _rebuild(client, auth_headers, doc)
    async with app.state.database.session_factory() as db:
        rows = list(
            (
                await db.scalars(
                    select(Chunk.page_number).where(Chunk.attachment_id == aid)
                )
            ).all()
        )
    after = await _request(client, auth_headers, "chat")
    wrong = bool(_unbound(labels, after["citations"]))
    print(
        "RECEIPT",
        MODE,
        name,
        parsed[:2],
        before["refusal"],
        len(rows),
        after["refusal"],
        wrong,
        flush=True,
    )
    if name.startswith("ok"):
        assert not after["refusal"] and not wrong
        assert [c["page"] for c in after["citations"] if c["quote"] == QUERY] == [
            labels.index(QUERY) + 1
        ]
        return
    assert before["refusal"] and not before["citations"]
    assert not rows and after["refusal"] and not after["citations"]
    # A fresh response can only return the page that is still physically present.
    fresh = Provider(path, case)
    assert await _parse(app, aid, path, fresh) == ("parsed", "success", 3)
    await _rebuild(client, auth_headers, doc)
    recovered = await _request(client, auth_headers, "chat")
    assert not _unbound(labels, recovered["citations"])
    cited = [c["page"] for c in recovered["citations"] if c["quote"] == QUERY]
    assert cited == ([labels.index(QUERY) + 1] if QUERY in labels else [])
