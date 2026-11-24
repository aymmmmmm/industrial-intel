from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

from bs4 import BeautifulSoup
from PIL import Image
import pytest
import qrcode

from app import article_images, reader_figures, supplemental_figures
from app.config import settings
from conftest import full_content


SEEQ_ARTICLE = "edee8e65-5832-4d4f-8bce-3337762226dc"
SEEQ_DOCUMENT = "d37d6a00-9040-4e81-8c8a-5c4e236e94d4"
GUIDE = "https://support.seeq.com/latest/cloud/capture#Creating-a-Capture"


def test_supplement_preserves_originals_and_deduplicates(monkeypatch):
    [guide] = supplemental_figures.supplemental_links(SEEQ_ARTICLE, SEEQ_DOCUMENT)
    assert guide["source_url"] == GUIDE and "官方操作手册补充截图" in guide["caption"]
    original = {
        "source_url": guide["article_source_url"],
        "caption": "原文趋势图",
        "preview_url": "https://example.org/trend.png",
        "preview_kind": "raster",
    }
    second = {**original, "caption": "原文配置图", "preview_url": "https://example.org/configuration.png"}
    links = [original, second]
    monkeypatch.setattr(reader_figures, "read_document_images", lambda _: {"links": links})

    def captions(article_id, doc_id):
        return [ref["caption"] for ref in reader_figures.reader_figures(article_id, [doc_id])["image_references"]]

    assert captions(SEEQ_ARTICLE, SEEQ_DOCUMENT) == [original["caption"], second["caption"], guide["caption"]]
    assert captions("other-article", SEEQ_DOCUMENT) == [original["caption"], second["caption"]]
    assert captions(SEEQ_ARTICLE, "other-document") == [original["caption"], second["caption"]]
    links[1] = {**second, "preview_url": guide["preview_url"]}
    assert captions(SEEQ_ARTICLE, SEEQ_DOCUMENT) == [original["caption"], second["caption"]]


def test_supplement_qr_requires_published_article_and_its_citation(parsed, monkeypatch):
    client, _, _, document, evidence = parsed
    content = full_content(evidence["id"])
    articles = [
        client.post("/api/admin/articles", json={"event_key": key, "content": content}).json()
        for key in ("with-manual", "without-manual")
    ]
    selected, unrelated = articles
    [guide] = supplemental_figures.supplemental_links(SEEQ_ARTICLE, SEEQ_DOCUMENT)
    monkeypatch.setattr(
        supplemental_figures, "_catalog",
        lambda: [{**guide, "article_id": selected["id"], "document_version_id": document["id"]}],
    )
    base = "/api/reader/articles/" + selected["id"]
    route = f"{base}/figure-links/{document['id']}/{sha256(GUIDE.encode()).hexdigest()[:20]}/qr.png"
    assert client.get(route).status_code == 404
    for article in articles:
        result = client.post(
            f"/api/admin/articles/{article['id']}/publish",
            json={"expected_revision": article["revision"], "evidence_reviewed": True},
        )
        assert result.status_code == 200
        article.update(result.json())
    body = client.get(base).json()
    assert not body["images"]
    [ref] = body["image_references"]
    assert ref["preview_url"] == guide["preview_url"] and ref["preview_kind"] == "raster"
    assert ref["source_url"] == GUIDE and ref["source_qr_url"] == route
    response = client.get(route)
    assert response.status_code == 200 and response.headers["content-type"] == "image/png"
    qr = qrcode.QRCode(box_size=8, border=4)
    qr.add_data(GUIDE)
    with Image.open(BytesIO(response.content)) as actual:
        assert actual.convert("1").tobytes() == qr.make_image().convert("1").tobytes()
    assert client.get(route.replace(selected["id"], unrelated["id"])).status_code == 404
    assert client.get(route.replace(document["id"], "other-document")).status_code == 404
    assert client.post(
        f"/api/admin/articles/{selected['id']}/withdraw", json={"expected_revision": selected["revision"]}
    ).status_code == 200
    assert client.get(route).status_code == 404


def test_future_article_reuses_verified_image_from_its_cited_document(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    source = "https://www.seeq.com/resources/blog/future-workbench-article/"
    manual = GUIDE.split("#")[0]
    html = f'<article><p>To annotate a chart, see <a href="{manual}">Creating a Capture</a>.</p></article>'.encode()
    raw_path = f"originals/{sha256(html).hexdigest()}.html"
    (tmp_path / "originals").mkdir()
    (tmp_path / raw_path).write_bytes(html)
    version = SimpleNamespace(id="future-doc", final_url=source, raw_path=raw_path, media_type="text/html")
    manifest = article_images.collect_document_images(version)
    [match] = manifest["supplemental_links"]
    assert manifest["status"] == "references" and not manifest["images"] and not manifest["links"]
    assert match["cited_from_url"] == source and match["cited_manual_url"] == manual
    [ref] = reader_figures.reader_figures("future-article", [version.id])["image_references"]
    assert ref["source_url"] == GUIDE and ref["preview_kind"] == "raster" and "官方操作手册补充截图" in ref["caption"]
    assert not reader_figures.reader_figures("future-article", ["unrelated-doc"])["image_references"]
    key = sha256(GUIDE.encode()).hexdigest()[:20]
    assert reader_figures.source_qr("future-article", version.id, key).startswith(b"\x89PNG")


@pytest.mark.parametrize("host,body", [
    ("www.seeq.com", '<p>Workbench Capture</p>'),
    ("www.seeq.com", '<p><a href="https://support.seeq.com/latest/cloud">Seeq Capture help</a></p>'),
    ("www.seeq.com", '<p><a href="https://support.seeq.com/latest/cloud/capture-other">Capture</a></p>'),
    ("other.example", f'<p>Capture: <a href="{GUIDE}">Seeq guide</a></p>'),
    ("www.seeq.com", f'<footer><p><a href="{GUIDE}">Help</a></p></footer>'),
    ("www.seeq.com", f'<div class="related-posts"><p><a href="{GUIDE}">Related manuals</a></p></div>'),
    ("www.seeq.com", f'<nav><ul><li><a href="{GUIDE}">Capture</a></li></ul></nav>'),
])
def test_unproven_manual_relationship_adds_no_supplement(host, body):
    soup = BeautifulSoup(f'<article>{body}</article>', "html.parser")
    assert not supplemental_figures.linked_manual_figures(soup, f"https://{host}/updates/article")


def test_openable_original_precedes_source_only_links_and_supplement(monkeypatch):
    [guide] = supplemental_figures.supplemental_links(SEEQ_ARTICLE, SEEQ_DOCUMENT)
    original = {"caption": "原文图 A", "source_url": guide["article_source_url"]}
    links = [
        original, {**original, "caption": "原文图 B"},
        {**original, "caption": "原文图 C", "preview_kind": "raster", "preview_url": "https://example.org/c.png"},
    ]
    monkeypatch.setattr(reader_figures, "read_document_images", lambda _: {"links": links})
    refs = reader_figures.reader_figures(SEEQ_ARTICLE, [SEEQ_DOCUMENT])["image_references"]
    assert [ref["caption"] for ref in refs] == ["原文图 C", "原文图 A", guide["caption"]]
