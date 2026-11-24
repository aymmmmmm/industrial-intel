from io import BytesIO
import shutil
import time

import pytest
from PIL import Image

from app.licensed_svg import _static_document, rasterize


def picture(elements):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'width="400" height="200" viewBox="0 0 400 200">' + elements + "</svg>"
    ).encode()


@pytest.mark.parametrize(
    "element",
    [
        '<image href="https://example.org/example.jpg"/>',
        "<script/>",
        '<path fill="url(https://example.org/color)" d="M0 0"/>',
        '<path onclick="ignore()"/>',
        "<style>path{fill:red}</style>",
        '<use href="https://example.org/f.svg#a"/>',
        '<g id="p"><use href="#p"/></g>',
        "<foreignObject/>",
        '<path xml:base="https://example.org/"/>',
    ],
)
def test_unsupported_svg_is_not_rendered(element):
    assert _static_document(picture(element)) is None


@pytest.mark.skipif(
    not shutil.which("gdk-pixbuf-thumbnailer") or not shutil.which("prlimit"), reason="renderer missing"
)
def test_local_vector_glyphs_and_clipping_return_real_colored_png():
    svg = picture(
        '<defs><path id="square" d="M0 0H100V100H0Z"/>'
        '<clipPath id="clip"><rect width="80" height="80"/></clipPath></defs>'
        '<rect width="400" height="200" fill="white"/>'
        '<g clip-path="url(#clip)"><use xlink:href="#square" fill="#ff0000"/></g>'
    )
    result = rasterize(svg, time.monotonic() + 5)
    with Image.open(BytesIO(result)) as image:
        assert image.width == 1600
        assert image.convert("RGB").getpixel((150, 150)) == (255, 0, 0)
        assert image.convert("RGB").getpixel((450, 150)) == (255, 255, 255)
    assert rasterize(svg, time.monotonic() - 1) is None
