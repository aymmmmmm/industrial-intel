from hashlib import sha256
from io import BytesIO
import shutil
from types import SimpleNamespace

from PIL import Image
import pytest
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app import article_images as media
from app import extraction
from app.config import settings


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    (tmp_path / "originals").mkdir()

    def add(raw, media_type="text/html", url="https://example.org/article"):
        ext = "pdf" if media_type == "application/pdf" else "html"
        name = "originals/" + sha256(raw).hexdigest() + "." + ext
        (tmp_path / name).write_bytes(raw)
        return SimpleNamespace(id="v1", raw_path=name, media_type=media_type, final_url=url)

    return add


def raster():
    out = BytesIO()
    Image.new("RGB", (500, 200), "teal").save(out, "PNG")
    return out.getvalue()


HTML = """
<html><head><meta name="author" content="Research Team">{license}</head>
<article><figure><img src="/logo.png" alt="Logo"></figure>
<figure id="result"><img src="{asset}"><figcaption>Figure 1. Measured performance{credit}.</figcaption></figure>
</article></html>"""


def test_html_stores_only_licensed_local_figure(archive, monkeypatch):
    source = HTML.format(
        license='<link rel="license" href="https://creativecommons.org/licenses/by/4.0/">',
        asset="/result.png",
        credit="",
    ).encode()

    def get(url, **kwargs):
        assert url == "https://example.org/result.png" and kwargs["origin"] == "example.org"
        return raster(), "image/png", url

    monkeypatch.setattr(media, "download", get)
    version = archive(source)
    result = media.collect_document_images(version)
    assert result["status"] == "ready" and result["checked_at"] and len(result["images"]) == 1
    assert result == media.read_document_images("v1")
    item = result["images"][0]
    assert item["attribution"] == "Research Team" and item["source_url"].endswith("#result")
    assert Image.open(media.cached_image_path("v1", item["key"])).size == (500, 200)
    assert media.cached_image_path("v2", item["key"]) is None
    assert media.cached_image_path("v1", "../v1.json") is None
    assert media.collect_document_images(version)["images"] == result["images"]


@pytest.mark.parametrize(
    ("license", "asset", "credit"),
    [
        ("", "/result.png", ""),
        ("https://creativecommons.org/licenses/by-nc-nd/4.0/", "/result.png", ""),
        ("https://creativecommons.org/licenses/by/4.0/", "//foreign.test/x", ""),
        ("https://creativecommons.org/licenses/by/4.0/", "/result.png", " (courtesy of a third party)"),
    ],
)
def test_html_references(archive, monkeypatch, license, asset, credit):
    page = "https://example.org/article"
    image = "https://example.org/result.png"
    doc = HTML.format(license=f'<link rel="license" href="{license}">', asset=asset, credit=credit).encode()
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        assert kwargs["origin"] == "example.org"
        if url == page:
            return doc, "text/html", page
        assert url == image
        return raster(), "image/png", image

    monkeypatch.setattr(media, "download", fetch)
    result = media.collect_document_images(archive(doc))
    assert result["status"] == "references" and not result["images"]
    ref = result["links"][0]
    assert ref["source_url"] == page + "#result"
    if asset == "/result.png" and not credit:
        assert calls == [page, image]
        assert ref["preview_url"] == image
        assert not (media._root() / "files").exists()
    else:
        assert not calls and "preview_url" not in ref


def test_redirect_origin_enforced_before_dns(monkeypatch):
    monkeypatch.setattr(extraction, "public_address", lambda *_: pytest.fail("unexpected DNS"))
    with pytest.raises(extraction.ImportFailure, match="原文所在"):
        extraction.download("https://other.test/img", origin="example.org", accepted_media=media.RASTER_MEDIA)


def test_html_invalid_raster_and_retry(archive, monkeypatch):
    doc = archive(
        HTML.format(
            license='<link rel="license" href="https://creativecommons.org/licenses/by/4.0/">',
            asset="/result.png",
            credit="",
        ).encode()
    )
    monkeypatch.setattr(media, "download", lambda url, **kw: (b"<html>", "image/png", url))
    assert media.collect_document_images(doc)["status"] == "references"

    def fail(*a, **kw):
        raise media.ImportFailure("连接超时")

    monkeypatch.setattr(media, "download", fail)
    assert media.collect_document_images(doc)["status"] == "retry"


@pytest.mark.skipif(
    not shutil.which("pdftohtml") or not shutil.which("prlimit"), reason="poppler unavailable"
)
@pytest.mark.parametrize(("has_rights", "expected"), [(True, "ready"), (False, "references")])
def test_pdf_exposes_only_corresponding_figure(archive, has_rights, expected):
    out = BytesIO()
    pdf = canvas.Canvas(out)
    pdf.setAuthor("Test Author")
    if has_rights:
        pdf.drawString(
            40, 700, "This work is licensed under a Creative Commons Attribution 4.0 International License."
        )
    pdf.showPage()
    pdf.drawImage(ImageReader(BytesIO(raster())), 80, 500, width=250, height=100)
    pdf.drawString(82, 482, "Figure 1. Held-out time series evaluation.")
    pdf.drawString(82, 180, "Figure 2. This has no corresponding raster.")
    pdf.save()
    result = media.collect_document_images(
        archive(out.getvalue(), "application/pdf", "https://example.org/x.pdf")
    )
    assert result["status"] == expected
    assert all(row["source_url"].endswith("#page=2") for row in result["links"])
    if has_rights:
        assert len(result["images"]) == 1 and result["images"][0]["caption"].startswith("Figure 1.")


def test_pdf_caption_stops_before_same_font_body():
    from xml.etree import ElementTree

    page = ElementTree.fromstring("""<page>
      <text top="587" left="315" width="244" height="12" font="2">Figure 1. PRISMA flow diagram of the study identification,</text>
      <text top="597" left="315" width="175" height="12" font="2">screening, eligibility, and inclusion process.</text>
      <text top="614" left="315" width="243" height="12" font="2">Before the quantitative synthesis, a final numerical consistency</text>
      <text top="626" left="315" width="243" height="12" font="2">check was performed.</text>
    </page>""")
    [(_, caption)] = list(media._captions(page))
    assert (
        caption
        == "Figure 1. PRISMA flow diagram of the study identification, screening, eligibility, and inclusion process."
    )


def test_visible_mathml_in_html_caption(archive):
    doc = archive(b"""<article><figure id="f9"><img src="/result.png"><figcaption>
    Figure 9: Evaluation metrics for <math><semantics><mn>438,176</mn>
    <annotation encoding="application/x-tex">438{,}176</annotation></semantics></math>
    and <math><semantics><mn>105,316</mn><annotation encoding="application/x-tex">105{,}316</annotation>
    </semantics></math> runs.</figcaption></figure></article>""")
    result = media.collect_document_images(doc)
    assert result["revision"] == media.FIGURE_REVISION
    assert result["links"][0]["caption"] == "Figure 9: Evaluation metrics for 438,176 and 105,316 runs."


def test_cms_caption_section_and_missing_article_figure(archive):
    doc = archive(b"""<article>
      <div><img src="/script.png" alt="IT Hub Example Script"><figcaption>IT Hub Example Script</figcaption></div>
      <h2 id="platform">IoT platform integration</h2><p><img src="/integration.png" alt="image.png"></p>
      <figure id="F2"><img src="" alt="Refer to caption"><figcaption>Figure 2: Raw paired gain distribution.</figcaption></figure>
      <div class="share"><a><img src="/share.png" alt=""></a></div>
    </article>""")
    result = media.collect_document_images(doc)
    links = {r["caption"]: r["source_url"] for r in result["links"]}
    assert links == {
        "IT Hub Example Script": "https://example.org/article",
        "原文《IoT platform integration》一节配图": "https://example.org/article#platform",
        "Figure 2: Raw paired gain distribution.": "https://example.org/article#F2",
    }
