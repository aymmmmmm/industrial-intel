from io import BytesIO
from xml.etree import ElementTree as ET

from PIL import Image
import pytest

from app import article_images, mdpi_figures
from app.config import settings

LICENSE = "https://creativecommons.org/licenses/by/4.0/"
XML = (
    """<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
<article-id pub-id-type="doi">10.3390/demo120123</article-id>
<contrib-group><contrib contrib-type="author"><name><given-names>Ana</given-names>
<surname>Li</surname></name></contrib></contrib-group>
<permissions><license><license-p><ext-link xlink:href="%s">CC BY</ext-link></license-p></license></permissions>
</article-meta></front><back><fig id="f2"><label>Figure 2</label><caption>
<p>Conveyor rig and bearing sensor placements.</p></caption><graphic xlink:href="f2.tif"/>
</fig></back></article>"""
    % LICENSE
)


def pages():
    first = ET.fromstring('<page number="1"><text>https://doi.org/10.3390/demo120123</text></page>')
    page = ET.Element("page", number="4")
    x = 60
    for word in "Figure 2. Conveyor rig and bearing sensor placements.".split():
        width = len(word) * 5
        item = ET.SubElement(page, "text", left=str(x), top="380", width=str(width), height="9")
        item.text = word
        x += width + 2
    return [first, page]


def test_split_caption_must_match_publisher_figure_and_pdf_doi():
    rows = mdpi_figures.match(XML.encode(), pages(), article_images._license_url)
    [(page, _, caption, license_url, author)] = rows
    assert (page, caption, license_url, author) == (
        4,
        "Figure 2. Conveyor rig and bearing sensor placements.",
        LICENSE,
        "Ana Li",
    )
    for old, new in [("10.3390/demo120123", "10.3390/demo12012"), ("Conveyor rig", "Different apparatus")]:
        assert not mdpi_figures.match(XML.replace(old, new).encode(), pages(), article_images._license_url)
    url = "https://mdpi-res.com/d_attachment/demo/demo-01-00123/article_deploy/demo-01-00123.pdf"
    assert mdpi_figures.metadata_url(url) == url[:-4] + ".xml"
    assert mdpi_figures.metadata_url(url.replace("mdpi-res.com", "example.org")) is None


@pytest.mark.parametrize(
    "credit", ["<attrib>Photo courtesy of a third party</attrib>", "<permissions/>", "<graphic/>"]
)
def test_restricted_or_multipart_figure_returns_only_reference(credit):
    xml = XML.replace("</fig>", credit + "</fig>")
    [row] = mdpi_figures.match(xml.encode(), pages(), article_images._license_url)
    assert row[3] == ""


def test_store_static_jpeg_from_archived_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    stream = BytesIO()
    Image.new("RGB", (600, 300), "blue").save(stream, "JPEG")
    key = article_images._store(stream.getvalue())
    assert key and (tmp_path / "article-images" / "files" / key).is_file()
