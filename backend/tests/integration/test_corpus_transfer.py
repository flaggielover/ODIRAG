"""Corpus export/import with de-identification (test database)."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from app.corpus.transfer import (
    deidentify,
    document_record,
    export_corpus,
    import_corpus,
    parse_records,
    summarise,
)
from app.models import Document, Source, SourceColumn


@pytest.mark.parametrize(
    ("text", "expected", "kinds"),
    [
        (
            "联系人：张老师，电话：028-12345678。",
            "联系人：[姓名]，电话：[电话]。",
            {"contact_name", "landline"},
        ),
        ("手机13812345678或+86 138-1234-5678", "手机[手机号]或[手机号]", {"mobile"}),
        ("邮箱zhang.san@sc.gov.cn", "邮箱[邮箱]", {"email"}),
        ("身份证号码51010019900101123X", "身份证号码[身份证号]", {"id_number"}),
        ("传真（028）86012345转8001", "传真[电话]", {"landline"}),
        ("经办人: 李四", "经办人: [姓名]", {"contact_name"}),
    ],
)
def test_personal_data_is_masked(text: str, expected: str, kinds: set[str]) -> None:
    masked, counts = deidentify(text)
    assert masked == expected
    assert set(counts) == kinds


@pytest.mark.parametrize(
    "text",
    [
        "政务服务热线12345",
        "川府发〔2023〕5号",
        "申报截止2026-03-31，补助300万元。",
        "统一社会信用代码91510100MA61234567",
        "项目编号2026051012345678",  # 16 digits: not an ID number
    ],
)
def test_policy_facts_are_kept(text: str) -> None:
    assert deidentify(text) == (text, {})


async def _seed(session) -> Document:
    source = Source(
        source_key="transfer-source",
        name="Transfer source",
        domain="transfer.gov",
        homepage_url="https://transfer.gov/",
        official_status="official",
    )
    column = SourceColumn(
        source=source,
        column_key="transfer",
        column_name="Transfer",
        column_url="https://transfer.gov/list",
        request_interval_seconds=0,
    )
    document = Document(
        document_id=str(uuid.uuid4()),
        source=source,
        source_column=column,
        title="研发补助通知",
        source_url="https://transfer.gov/1",
        content="补助300万元。联系人：王老师，电话：028-87654321。",
        word_count=30,
        final_status="approved",
        index_status="indexed",
        version=3,
    )
    pending = Document(
        document_id=str(uuid.uuid4()),
        source=source,
        source_column=column,
        title="未审核",
        source_url="https://transfer.gov/2",
        content="未审核内容",
        final_status="pending",
    )
    session.add_all([document, pending])
    await session.commit()
    return document


async def test_export_then_import_round_trip(app) -> None:
    async with app.state.database.session_factory() as session:
        document = await _seed(session)
        records = list(await export_corpus(session))
        assert [record["document_id"] for record in records] == [document.document_id]
        record = records[0]
        assert record["content"] == "补助300万元。联系人：[姓名]，电话：[电话]。"
        assert "王老师" not in json.dumps(records, ensure_ascii=False)
        assert summarise(records).masked == {"landline": 1, "contact_name": 1}
        assert document_record(document, deidentified=False)["content"] == document.content

        lines = [json.dumps(record, ensure_ascii=False) for record in records]
        parsed = parse_records(lines)
        # Existing ids are skipped: importing into the same database is a no-op.
        assert await import_corpus(session, parsed) == []

        fresh = dict(parsed[0], document_id=str(uuid.uuid4()))
        inserted = await import_corpus(session, [fresh])
        assert len(inserted) == 1
        imported = await session.get(Document, inserted[0])
        assert imported is not None
        assert (imported.final_status, imported.index_status) == ("approved", "pending")
        assert imported.content == record["content"] and imported.version == 3
        again = await import_corpus(session, [dict(fresh, document_id=str(uuid.uuid4()))])
        assert len(again) == 1
        sources = await session.scalar(
            select(func.count()).select_from(Source).where(Source.source_key == "experiment-import")
        )
        assert sources == 1

        tampered = dict(parsed[0], content="被改动")
        with pytest.raises(ValueError, match="content_sha256"):
            parse_records([json.dumps(tampered, ensure_ascii=False)])
