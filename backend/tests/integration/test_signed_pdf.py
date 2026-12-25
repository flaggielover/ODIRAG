"""Native evidence survives decorations; real scan gaps never reach answers."""

import pytest

from app.models import Attachment, Document, Source
from app.repositories.documents import DocumentRepository
from app.services.parsing import ParsingService
from tests.unit.test_pdf_decoration import SEAL, signed_pdf


@pytest.mark.parametrize(
    "rectangles,options,eligible",
    [
        ([], {}, True),
        ([(350, 60, 478, 188)], {}, True),
        ([(350, 60, 492, 202)], {}, True),
        ([SEAL, (200, 60, 320, 180)], {}, True),
        ([(260, 60, 380, 180)], dict(size=(420, 595)), True),
        ([SEAL], dict(label="2025.3.1"), True),
        ([(250, 500, 264, 514)], dict(label="- 3 -"), True),
        ([(40, 60, 280, 120)], dict(label="附件"), False),
        ([(40, 60, 200, 150)], dict(label="附件"), False),
        ([(40, 50, 160, 170)], dict(label="附件"), False),
        ([(40, 50, 160, 170), (160, 50, 280, 170)], {}, False),
        (
            [(40, 50, 100, 110), (100, 50, 160, 110), (40, 110, 100, 170), (100, 110, 160, 170)],
            {},
            False,
        ),
        ([SEAL], {}, True),
        ([(45, 50, 102, 107)], dict(cover=True, label="惠渔补助办法"), True),
        ([(40, 50, 54, 64)], dict(label="附件"), True),
        ([(0, 0, 595, 842)], dict(label=""), False),
        ([(0, 0, 595, 421)], dict(label="3"), False),
        ([(0, y, 595, y + 12) for y in range(0, 420, 12)], dict(label="附件"), False),
    ],
)
async def test_signed_notice_to_chat(
    app, client, auth_headers, tmp_path, rectangles, options, eligible
):
    path = tmp_path / "notice.pdf"
    path.write_bytes(signed_pdf(rectangles, **options))
    async with app.state.database.session_factory() as session:
        doc = Document(
            document_id="signed",
            title="渔船更新补助办法",
            source_url="https://example.gov/notice",
            source=Source(
                source_key="signed",
                name="渔业局",
                domain="example.gov",
                homepage_url="https://example.gov",
                official_status="official",
            ),
            content="有关规定详见附件。",
            final_status="approved",
        )
        session.add(doc)
        await session.flush()
        item = Attachment(
            document_id=doc.id,
            attachment_name=path.name,
            source_url="https://example.gov/notice.pdf",
            mime_type="application/pdf",
            local_path=str(path),
            download_status="completed",
        )
        session.add(item)
        await session.commit()
        service = ParsingService(DocumentRepository(session))
        if eligible:
            await service.parse_attachment(item.id)
            assert item.parse_status == "parsed" and item.ocr_status == "not_required"
        else:
            with pytest.raises(ValueError, match="requires OCR"):
                await service.parse_attachment(item.id)
            assert item.error_code == "OCR_PROVIDER_UNAVAILABLE"
    (await client.post(f"/api/documents/{doc.id}/reindex", headers=auth_headers)).raise_for_status()
    response = await client.post(
        "/api/chat", headers=auth_headers, json={"query": "每艘老旧渔船更新补助金额是多少？"}
    )
    response.raise_for_status()
    result = response.json()
    if eligible:
        assert not result["refusal"] and "5万元" in result["answer"], result["refusal_reasons"]
        assert any("5万元" in c["quote"] and c["page"] for c in result["citations"])
    else:
        assert result["refusal"] and not result["citations"] and "5万元" not in result["answer"]


@pytest.mark.parametrize(
    "label",
    [
        "海口市海洋局\n2025年3月1日\n3",
        "海口市海洋局\n2025年3月1日\n第3页",
        "海口市海洋局（公章）",
        "2025年3月1日印发",
        "海南大学",
        "某渔业有限公司",
        "市渔业技术中心",
        "市渔业协会",
        "二○二五年三月一日",
    ],
)
async def test_native_signature_without_suffix_dictionary(
    app, client, auth_headers, tmp_path, label
):
    await test_signed_notice_to_chat(
        app, client, auth_headers, tmp_path, [SEAL], {"label": label}, True
    )


@pytest.mark.parametrize("box", [(350, 60, 469, 172), (350, 60, 478, 182)])
async def test_padded_stamp_with_native_signature(app, client, auth_headers, tmp_path, box):
    await test_signed_notice_to_chat(app, client, auth_headers, tmp_path, [box], {}, True)


@pytest.mark.parametrize(
    "boxes",
    [
        [(350, 60, 517, 227)],
        [(350, 60, 517, 227), (150, 60, 317, 227)],
    ],
)
async def test_unexplained_large_squares_do_not_disappear(
    app, client, auth_headers, tmp_path, boxes
):
    await test_signed_notice_to_chat(app, client, auth_headers, tmp_path, boxes, {}, False)
