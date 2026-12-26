"""Experiment only. Capture a prior OCR response, then inject it in a second job."""

from hashlib import sha256

import pymupdf
import pytest
from sqlalchemy import select

from app.models import Attachment, Chunk
from app.repositories.attachment_snapshot import snapshot
from tests.integration.replay_ocr_pages import (
    LEFT,
    QUERY,
    RIGHT,
    Case,
    Provider,
    _parse,
    _rebuild,
    _request,
    _seed,
    _unbound,
    _write_pdf,
)

ORIGINAL = (QUERY, LEFT, RIGHT)
REVISED = (LEFT, QUERY, RIGHT)
REMOVED = (LEFT, "ENTRY HAS BEEN REMOVED", RIGHT)
CASES = {
    "same-fresh": (ORIGINAL, False, False),
    "moved-fresh": (REVISED, True, False),
    "same-replayed": (ORIGINAL, False, True),
    "new-bytes-same-words": (ORIGINAL, True, True),
    "moved-replayed": (REVISED, True, True),
    "removed-replayed": (REMOVED, True, True),
}


async def _read(app, aid, path):
    async with app.state.database.session_factory() as db:
        item = await db.get(Attachment, aid)
        assert item.file_hash == sha256(path.read_bytes()).hexdigest()
        return snapshot(item), item.parsed_text


@pytest.mark.parametrize("name", CASES)
async def test_prior_job_cannot_supply_new_task(app, client, auth_headers, tmp_path, name):
    physical, replace_file, replay = CASES[name]
    path = tmp_path / "first.pdf"
    first = Case(ORIGINAL, ORIGINAL)
    _write_pdf(path, first)
    doc, aid = await _seed(app, client, auth_headers)
    job_a = Provider(path, first)
    assert await _parse(app, aid, path, job_a) == ("parsed", "success", 3)
    assert job_a.calls == 1
    state_a, words_a = await _read(app, aid, path)
    await _rebuild(client, auth_headers, doc)
    active_a = await _request(client, auth_headers, "chat")
    assert not active_a["refusal"] and active_a["citations"]
    assert not _unbound(ORIGINAL, active_a["citations"])

    second = Case(physical, physical)
    if replace_file:
        path = tmp_path / "second.pdf"
        _write_pdf(path, second)
        # Distinct source revisions must not depend on random trailer IDs.
        with pymupdf.open(path) as replacement:
            replacement.set_metadata({"subject": "independent revision B"})
            replacement.saveIncr()
        with pymupdf.open(path) as replacement:
            assert replacement.metadata["subject"] == "independent revision B"
            assert len(replacement) == 3
        assert job_a.expected != path.read_bytes()
    job_b = Provider(path, second)
    if replay:
        job_b.response = job_a.response
    assert (job_b.response is job_a.response) == replay
    parsed, ocr, n = await _parse(app, aid, path, job_b)
    assert job_b.calls == 1
    state_b, words_b = await _read(app, aid, path)
    before = await _request(client, auth_headers, "chat")
    await _rebuild(client, auth_headers, doc)
    async with app.state.database.session_factory() as db:
        rows = list(
            (
                await db.execute(
                    select(Chunk.page_number, Chunk.attachment_snapshot)
                    .where(Chunk.attachment_id == aid)
                    .order_by(Chunk.page_number)
                )
            ).all()
        )
    after = await _request(client, auth_headers, "chat")
    cited = [c["page"] for c in after["citations"] if c["quote"] == QUERY]
    wrong = _unbound(physical, after["citations"])
    print(
        "JOBS",
        name,
        parsed,
        ocr,
        n,
        state_a == state_b,
        words_a == words_b,
        before["refusal"],
        len(rows),
        all(bound == state_b for _, bound in rows),
        after["refusal"],
        cited,
        wrong,
        flush=True,
    )
    if replace_file:
        assert before["refusal"] and not before["citations"]
    if replay:
        # Proposed trusted-task invariant, not an assertion of today's API guarantee.
        assert after["refusal"] and not after["citations"] and not rows
    else:
        assert not after["refusal"] and cited == [physical.index(QUERY) + 1]
        assert not wrong and [p for p, _ in rows] == [1, 2, 3]
        assert all(bound == state_b for _, bound in rows)
