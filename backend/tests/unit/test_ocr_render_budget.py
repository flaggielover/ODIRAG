"""Check raster dimensions before requesting pixels from the renderer."""

from types import SimpleNamespace
from unittest.mock import Mock

import pymupdf
import pytest

from app.ocr import tesseract_worker as worker


@pytest.mark.parametrize("pdf,dpi,side", [(False, 96, 96), (True, 200, 200)])
def test_preflight_counts_pixels_at_render_resolution(monkeypatch, pdf, dpi, side):
    page = Mock(rect=SimpleNamespace(width=72, height=72))
    pixels = page.get_pixmap.return_value
    pixels.width = pixels.height = side
    pixels.tobytes.return_value = b"pixels"
    monkeypatch.setattr(worker, "MAX_PIXELS", side * side - 1)
    with pytest.raises(ValueError, match="page too large"):
        worker.render(page, pdf)
    page.get_pixmap.assert_not_called()
    monkeypatch.setattr(worker, "MAX_PIXELS", side * side)
    assert worker.render(page, pdf) == b"pixels"
    page.get_pixmap.assert_called_once_with(dpi=dpi, alpha=False)
    pixels.width += 1
    with pytest.raises(ValueError, match="page too large"):
        worker.render(page, pdf)
    pixels.tobytes.assert_called_once()


@pytest.mark.parametrize("width,height", [(72.1, 72), (72, 72.1)])
def test_each_axis_rounds_up_before_allocation(monkeypatch, width, height):
    page = Mock(rect=SimpleNamespace(width=width, height=height))
    page.get_pixmap.return_value.width = page.get_pixmap.return_value.height = 97
    monkeypatch.setattr(worker, "MAX_PIXELS", 96 * 96)
    with pytest.raises(ValueError, match="page too large"):
        worker.render(page, False)
    page.get_pixmap.assert_not_called()


def test_real_image_page_coordinates_are_points(monkeypatch):
    with pymupdf.open() as doc:
        page = doc.new_page(width=72, height=72)
        png = page.get_pixmap(dpi=96).tobytes("png")
    with pymupdf.open(stream=png, filetype="png") as doc:
        page = doc[0]
        assert page.rect.width == page.rect.height == 72
        monkeypatch.setattr(worker, "MAX_PIXELS", 96**2)
        assert worker.render(page, False).startswith(b"\x89PNG")
        monkeypatch.setattr(worker, "MAX_PIXELS", 96**2 - 1)
        with monkeypatch.context() as patch:
            renderer = Mock(wraps=page.get_pixmap)
            patch.setattr(page, "get_pixmap", renderer)
            with pytest.raises(ValueError, match="page too large"):
                worker.render(page, False)
            renderer.assert_not_called()
