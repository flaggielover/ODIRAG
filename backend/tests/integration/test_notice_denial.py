"""A retrieval hit alone is never evidence that its source ended at the cut."""

import json
from dataclasses import asdict, replace

import pytest
from sqlalchemy import event

from app.bm25 import BM25Index
from app.models import Attachment, Chunk, Document, Source
from app.rag.notice_denial import complete_denial
from app.rag.timing import timing_conflict
from app.repositories.indexing import IndexRepository
from app.retrieval import RetrievalHit
from app.services.bm25 import BM25RebuildService

_TITLE = "南桥市渔港更新补助办法"
_CLAIM = f"《{_TITLE}》施行日期调整为2024年7月1日的说法不属实。"
_TRUE = f"《{_TITLE}》施行日期调整为2024年8月1日。"
_SOURCE = RetrievalHit("c", "src", "本办法自2024年1月1日起施行。", _TITLE, "", 1.0)


async def _build(app, case):
    async with app.state.database.session_factory() as session:
        source = Source(
            source_key="dates",
            name="市政府",
            domain="example.gov",
            homepage_url="https://example.gov",
            official_status="official",
        )
        content = {
            "truncated": _CLAIM + "\n" + _TRUE,
            "indent": "  " + _CLAIM,
            "mixed": _CLAIM + _TRUE,
        }.get(case, _CLAIM)
        document = Document(
            document_id="notice",
            title="情况说明",
            source=source,
            content=content,
            source_url="https://example.gov/a",
            final_status="approved",
            index_status="indexed",
        )
        session.add(document)
        await session.flush()
        if case == "attachment":
            session.add(
                Attachment(
                    document_id=document.id,
                    attachment_name="a.pdf",
                    source_url="https://example.gov/a.pdf",
                )
            )
        session.add(
            Chunk(
                chunk_id="first",
                document_id=document.id,
                chunk_index=0,
                content=content if case == "mixed" else _CLAIM,
                content_hash="h",
                vector_status="indexed",
                attachment_snapshot="stale" if case == "orphan" else None,
            )
        )
        if case == "missing":
            session.add(
                Chunk(
                    chunk_id="extra",
                    document_id=document.id,
                    chunk_index=1,
                    content=_TRUE,
                    content_hash="h2",
                    vector_status="pending",
                )
            )
        await session.commit()
        sql = []

        def capture(*args):
            sql.append(str(args[2]))

        engine = app.state.database.async_engine.sync_engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            index = await BM25RebuildService(IndexRepository(session)).build_index()
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert len(sql) == 1
        return index


@pytest.mark.parametrize(
    "case", ["truncated", "indent", "missing", "attachment", "mixed", "orphan"]
)
async def test_incomplete_denial_cannot_cancel_change(app, case):
    index = await _build(app, case)
    hits = index.search(_TITLE, 10)
    assert len(hits) == 1
    assert not complete_denial(hits[0], _TITLE)
    assert timing_conflict([_SOURCE], hits)


async def test_live_rebuild_is_distinct_from_json_and_does_not_change_search(app, tmp_path):
    index = await _build(app, "complete")
    hit = index.search(_TITLE, 10)[0]
    assert complete_denial(hit, _TITLE)
    assert not timing_conflict([_SOURCE], [hit])
    assert not index.search("complete_body", 10)
    assert not index.search(_TITLE, 10, {"complete_body": True})
    trace = json.dumps(asdict(hit))
    assert "complete_body" not in trace and "record" not in trace
    path = tmp_path / "test.json"
    index.save(path)
    raw = path.read_text()
    assert "complete_body" not in raw and "record" not in raw
    restored = BM25Index.load(path)
    assert restored.retrieval_fingerprint() == index.retrieval_fingerprint()
    reloaded = restored.search(_TITLE, 10)
    assert reloaded == [hit]
    assert timing_conflict([_SOURCE], reloaded)
    for changed in (
        replace(hit, document_id="other"),
        replace(hit, title="关于延期的通知"),
        replace(hit, content=_CLAIM + _TRUE),
        replace(hit, chunk_id="other"),
        replace(hit, metadata={**hit.metadata, "complete_body": True, "chunk_total": 1}),
    ):
        assert not complete_denial(changed, _TITLE)
    for schema in (1, 2):
        data = json.loads(raw)
        data["schema_version"] = schema
        data["documents"][0]["metadata"].update(complete_body=True, chunk_total=1, record=True)
        path.write_text(json.dumps(data))
        forged = BM25Index.load(path).search(_TITLE, 10)
        assert timing_conflict([_SOURCE], forged)
