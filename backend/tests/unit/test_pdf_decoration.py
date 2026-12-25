"""Do not let small seals suppress unrelated native evidence."""

import pymupdf
import pytest

from app.parsers.pdf import PdfParser


def signed_pdf(
    rectangles, *, label="海南省农业农村厅\n2025年3月1日", rotation=0, cover=False, size=(595, 842)
):
    with pymupdf.open() as doc:
        for i in (1, 2):
            page = doc.new_page(width=595, height=842)
            page.insert_textbox(
                (60, 60, 535, 780),
                f"第{i}条 每艘老旧渔船更新补助金额为5万元。" * 20,
                fontname="china-s",
                fontsize=12,
            )
        page = doc.new_page(width=size[0], height=size[1], pno=0 if cover else -1)
        page.insert_text((min(350, size[0] - 140), 100), label, fontname="china-s", fontsize=12)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 100, 100), False)
        pix.set_rect(pix.irect, (200, 0, 0))
        for rect in rectangles:
            page.insert_image(rect, pixmap=pix, keep_proportion=False)
        page.set_rotation(rotation)
        return doc.tobytes()


SEAL = (350, 60, 470, 180)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "rectangles,options",
    [
        ([], {}),
        ([SEAL], {}),
        ([SEAL, SEAL], {}),
        ([(45, 50, 102, 107)], dict(cover=True, label="惠渔补助办法")),
        ([(40, 50, 54, 64)], dict(label="附件")),
    ],
)
def test_decorations_preserve_native_body(rotation, rectangles, options):
    result = PdfParser().parse(signed_pdf(rectangles, rotation=rotation, **options))
    assert not result.requires_ocr
    assert "补助金额为5万元" in result.text


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize(
    "rectangles,label",
    [
        ([(0, 0, 595, 842)], ""),
        ([(0, 0, 595, 421)], "3"),
        ([(0, y, 595, y + 12) for y in range(0, 420, 12)], "附件"),
        ([(0, 0, 110, 100), (120, 0, 230, 100)], "附件"),
        ([SEAL], ""),
        ([SEAL], "3"),
    ],
)
def test_scans_and_unexplained_images_fail_closed(rotation, rectangles, label):
    result = PdfParser().parse(signed_pdf(rectangles, label=label, rotation=rotation))
    assert result.requires_ocr


@pytest.mark.parametrize("width,required", [(124, False), (126, True)])
def test_area_boundary_on_a4(width, required):
    # 595 * 842 * 3% = 15029.7 square points.
    assert PdfParser().parse(signed_pdf([(0, 0, width, 120)])).requires_ocr is required


@pytest.mark.parametrize("bbox", [None, (0, 0, 0, 1), (0, 0, float("inf"), 1)])
def test_unknown_image_geometry_is_not_a_decoration(monkeypatch, bbox):
    monkeypatch.setattr(pymupdf.Page, "get_image_info", lambda page: [{"bbox": bbox}])
    assert PdfParser().parse(signed_pdf([SEAL])).requires_ocr


@pytest.mark.parametrize("side", [119, 142, 167])
@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("ink", [(0, 0, 0), (200, 0, 0)])
def test_table_pixels_at_signature_are_not_a_seal(side, rotation, ink):
    with pymupdf.open(
        stream=signed_pdf([(350, 60, 350 + side, 60 + side)], rotation=rotation), filetype="pdf"
    ) as doc:
        page = doc[-1]
        xref = page.get_images()[0][0]
        table = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 120), False)
        table.set_rect(table.irect, (255, 255, 255))
        for offset in range(0, 120, 20):
            table.set_rect(pymupdf.IRect(0, offset, 120, offset + 2), ink)
            table.set_rect(pymupdf.IRect(offset, 0, offset + 2, 120), ink)
        page.replace_image(xref, pixmap=table)
        payload = doc.tobytes()
    assert PdfParser().parse(payload).requires_ocr
