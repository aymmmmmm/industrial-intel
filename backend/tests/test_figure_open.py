from hashlib import sha256
from io import BytesIO
import time

from PIL import Image
import pytest
import qrcode

from app import article_images, licensed_svg, reader_figures
from conftest import full_content, sign_in


PAPER = "https://arxiv.org/html/2611.08918"
ASSET = PAPER + "v1/fig.svg"


def arxiv_figure(asset, license_name, tag="object", caption="Figure 2: Benchmark trajectories.", page=PAPER):
    child = (
        f'<object type="image/svg+xml" data="{asset}"></object>'
        if tag == "object"
        else f'<img src="{asset}">'
    )
    if tag == "object":
        child = '<img src="" alt="Refer to caption" class="ltx_missing_image">' + child
    html = f"""
        <head><meta name="citation_author" content="Paper Author"></head>
        <div id="infobox"><a id="license-tr" href="https://info.arxiv.org/help/license/index.html#licenses-available">License: {license_name}</a>
        <a href="/abs/2611.08918v1">arXiv:2611.08918v1</a></div>
        <article><figure id="S4.F2">{child}<figcaption>{caption}</figcaption></figure></article>"""
    result = {"images": [], "links": []}
    article_images._html(html.encode(), page, time.monotonic() + 5, result)
    return result


def test_current_paper_author_license_enables_inline_svg(monkeypatch):
    raster = BytesIO()
    Image.new("RGB", (230, 100)).save(raster, "PNG")
    downloads = []

    def fetch(url, origin, accepted, *args):
        downloads.append(url)
        assert origin == "arxiv.org" and accepted == {"image/svg+xml"}
        return b"test SVG"

    def convert(raw, deadline):
        assert raw == b"test SVG"
        return raster.getvalue()

    monkeypatch.setattr(article_images, "_fetch", fetch)
    monkeypatch.setattr(licensed_svg, "rasterize", convert)
    monkeypatch.setattr(article_images, "_store", lambda raw: sha256(raw).hexdigest() + ".png")
    result = arxiv_figure(ASSET, "CC BY 4.0")
    [image] = result["images"]
    assert downloads == [ASSET]
    assert image["license"] == "https://creativecommons.org/licenses/by/4.0/"
    assert image["attribution"] == "Paper Author"
    assert image["source_url"] == PAPER + "v1#S4.F2"


@pytest.mark.parametrize(
    "license_name, caption, vector",
    [
        ("arXiv.org perpetual non-exclusive license", "Figure 2: Experimental comparison.", False),
        ("CC BY-NC-SA 4.0", "Figure 2: Experimental comparison.", True),
        ("CC BY 4.0", "Figure 2: Experimental comparison; reproduced with permission.", True),
    ],
)
def test_reference_opens_at_publisher_without_copying_asset(monkeypatch, license_name, caption, vector):
    monkeypatch.setattr(article_images, "_fetch", lambda *_: pytest.fail("restricted image was fetched"))
    url = ASSET if vector else PAPER + "v1/chart.png"
    result = arxiv_figure(url, license_name, "object" if vector else "img", caption)
    assert result["images"] == []
    [ref] = result["links"]
    assert ref["preview_url"] == url
    assert ref["preview_kind"] == ("svg" if vector else "raster")


@pytest.mark.parametrize(
    "source",
    [
        "https://arxiv.org/html/2611.08918v2/fig.svg",
        "https://arxiv.org/html/2611.11111v1/chart.png",
        "https://elsewhere.example/chart.png",
    ],
)
def test_paper_cannot_supply_shared_preview_or_inline_rights_to_unrelated_figure(monkeypatch, source):
    monkeypatch.setattr(article_images, "_fetch", lambda *_: pytest.fail("wrong source was fetched"))
    result = arxiv_figure(source, "CC BY 4.0", "object" if source.endswith(".svg") else "img")
    assert result["images"] == []
    [ref] = result["links"]
    assert "preview_url" not in ref
    assert ref["source_url"] == PAPER + "v1#S4.F2"


def test_original_qr_matches_published_document_and_is_hidden_on_withdrawal(parsed, monkeypatch):
    client, _, _, doc, evidence = parsed
    dest = "https://example.org/source#diagram-2"
    manifest = {"images": [], "links": [{"source_url": dest, "caption": "流程图"}]}
    monkeypatch.setattr(
        reader_figures,
        "read_document_images",
        lambda doc_id: manifest if doc_id == doc["id"] else {"links": []},
    )
    article = client.post(
        "/api/admin/articles", json={"event_key": "source-qr", "content": full_content(evidence["id"])}
    ).json()
    base = "/api/reader/articles/" + article["id"]
    route = f"{base}/figure-links/{doc['id']}/{sha256(dest.encode()).hexdigest()[:20]}/qr.png"
    assert client.get(route).status_code == 404
    pub = client.post(
        "/api/admin/articles/" + article["id"] + "/publish",
        json={"expected_revision": article["revision"], "evidence_reviewed": True},
    ).json()
    client.post("/api/auth/logout")
    assert client.get(base).json()["image_references"][0]["source_qr_url"] == route
    response = client.get(route)
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    with Image.open(BytesIO(response.content)) as im:
        expected = qrcode.QRCode(box_size=8, border=4)
        expected.add_data(dest)
        intended = expected.make_image().convert("1")
        assert im.size == intended.size and im.convert("1").tobytes() == intended.tobytes()
    assert client.get(route.replace(doc["id"], "unrelated-document")).status_code == 404
    assert client.get(route.replace(sha256(dest.encode()).hexdigest()[:20], "unknown")).status_code == 404
    sign_in(client)
    result = client.post(
        f"/api/admin/articles/{article['id']}/withdraw", json={"expected_revision": pub["revision"]}
    )
    assert result.status_code == 200
    assert client.get(route).status_code == 404
