from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
import time
from urllib.parse import urlsplit

from PIL import Image
import pytest

from app import article_images as media, figure_worker
from app.models import now
from conftest import full_content


PAGE = "https://www.seeq.com/resources/blog/example/"
OLD = ("https://cdn-ilfamnp.nitrocdn.com/dYNyLkptyHOwReENgaawZGlaOYdhwjFJ/assets/images/optimized/"
       "rev-24109a0/www.seeq.com/wp-content/uploads/Screenshot-workbench-scaled.png")
NEW = OLD.replace("24109a0", "cb09478")


def page(asset, canonical=PAGE, wp_id="13276", context="Capture in Workbench."):
    return (f'<head><link rel="canonical" href="{canonical}"></head><article><div class="post-body">'
            f'<p>{context}</p><figure class="wp-block-image"><img class="wp-image-{wp_id}" width="640" '
            f'height="320" nitro-lazy-src="{asset}"></figure></div></article>').encode()


def png(size=(640, 320)):
    raw = BytesIO()
    Image.new("RGB", size).save(raw, format="PNG")
    return raw.getvalue()


@pytest.fixture
def collect(tmp_path, monkeypatch):
    archived = page(OLD)
    path = f"originals/{sha256(archived).hexdigest()}.html"
    (tmp_path / "originals").mkdir()
    (tmp_path / path).write_bytes(archived)
    monkeypatch.setattr(media.settings, "data_dir", tmp_path)
    version = SimpleNamespace(id="seeq-test", raw_path=path, media_type="text/html", final_url=PAGE)

    def run(responses):
        def fetch(url, **kwargs):
            assert kwargs["origin"] == ("www.seeq.com" if url == PAGE else "cdn-ilfamnp.nitrocdn.com")
            reply = responses[url]
            if isinstance(reply, Exception):
                raise reply
            return reply, ("text/html" if url == PAGE else "image/png"), url

        monkeypatch.setattr(media, "download", fetch)
        return media.collect_document_images(version)

    return run


def test_rotated_original_and_failures(collect, tmp_path):
    initial = collect({PAGE: page(NEW), NEW: png()})
    assert initial["links"][0]["preview_url"] == NEW
    assert initial["links"][0]["preview_kind"] == "raster"
    assert initial["images"] == [] and not (tmp_path / "article-images/files").exists()
    failed = media.ImportFailure("来源返回 HTTP 503")
    retry = collect({PAGE: failed, NEW: failed})
    assert retry["status"] == "retry" and retry["links"] == initial["links"]
    assert retry["preview_verified_at"] == initial["preview_verified_at"]
    expired = datetime.now(timezone.utc) - timedelta(days=3)
    retry["preview_verified_at"][NEW] = expired.isoformat()

    (tmp_path / "article-images/documents/seeq-test.json").write_text(json.dumps(retry))
    assert "preview_url" not in collect({PAGE: failed, NEW: failed})["links"][0]
    collect({PAGE: page(NEW), NEW: png()})
    removed = collect({PAGE: failed, NEW: media.ImportFailure("来源返回 HTTP 404")})
    assert removed["links"][0]["source_url"] == PAGE and "preview_url" not in removed["links"][0]


@pytest.mark.parametrize("candidate", [page(NEW, canonical=PAGE + "other/"), page(NEW, wp_id="7"),
                                       page(NEW.replace("workbench", "other")), page(NEW, context="Another chart."),
                                       page(NEW.replace("dYNyLk", "OTHER")), page(NEW.replace("cdn-ilfamnp", "cdn-other"))])
def test_mismatched_identity_never_downloaded(collect, candidate):
    result = collect({PAGE: candidate})
    assert result["links"][0]["source_url"] == PAGE and "preview_url" not in result["links"][0]


@pytest.mark.parametrize("data", [b"not an image", png((320, 250)), png()[:45]])
def test_invalid_raster_does_not_open(collect, data):
    assert "preview_url" not in collect({PAGE: page(NEW), NEW: data})["links"][0]


@pytest.mark.parametrize(("article", "asset"), [
    ("https://other.example/news", "https://other.example/uploads/diagram.png"),
    ("https://www.emqx.com/news", "https://assets.emqx.com/images/diagram.png"),
    ("https://litmus.io/news", "https://litmus.io/_next/image?url=https%3A%2F%2Fimages.ctfassets.net%2F7xdd0wzmxlfo%2Fasset%2Frev%2Fdiagram.png&w=1200"),
    ("https://press.siemens.com/news", "https://assets.new.siemens.com/siemens/assets/api/uuid:38ea57b1-a96b-466f-a4c5-12c8bf68e213/Factory.jpg"),
])
def test_same_site_and_publisher_declared_cdns(monkeypatch, article, asset):
    html = (f'<head><link rel="canonical" href="{article}"></head><article><figure id="f1">'
            f'<img src="{asset}"><figcaption>Figure 1. Production workflow.</figcaption></figure></article>').encode()
    requests = []

    def fetch(url, **kwargs):
        assert kwargs["origin"] == urlsplit(url).netloc
        requests.append(url)
        if url == article:
            return html, "text/html", url
        assert url == asset
        final_url = url.replace("/Factory.jpg", "/width:4320/Factory.jpg")
        return png(), "image/png", final_url

    monkeypatch.setattr(media, "download", fetch)
    result = {"images": [], "links": []}
    media._html(html, article, time.monotonic() + 15, result)
    assert requests == [article, asset]
    assert result["refresh_publisher_images"] and result["links"][0]["preview_url"] == asset


@pytest.mark.parametrize("canonical", [
    "",
    '<link rel="canonical" href="/article">',
    '<link rel="license" href="https://creativecommons.org/licenses/by-nc/4.0/">',
])
def test_declared_alternative_and_stop_after_two(monkeypatch, canonical):
    article = "https://factory.example/article"
    def html(revision):
        figures = "".join(
            f'<figure id="fig{idx}"><img src="/rev-{revision}/chart{idx}.png" '
            f'srcset="/rev-{revision}/chart{idx}-640x320.png 640w">'
            f'<figcaption>Figure {idx}. Factory workflow.</figcaption></figure>' for idx in range(1, 5)
        )
        return f"<head>{canonical}</head><article>{figures}</article>".encode()
    calls = []
    def fetch(url, **kwargs):
        calls.append(url)
        if url == article:
            return html("bbbbbb"), "text/html", url
        if url.endswith("chart1.png"):
            raise media.ImportFailure("来源返回 HTTP 404")
        return png(), "image/png", url

    monkeypatch.setattr(media, "download", fetch)
    result = {"images": [], "links": []}
    media._html(html("aaaaaa"), article, time.monotonic() + 15, result)
    assert [url.rsplit("/", 1)[-1] for url in calls] == ["article", "chart1.png", "chart1-640x320.png", "chart2.png"]
    assert len([link for link in result["links"] if link.get("preview_url")]) == 2
    assert len(result["links"]) == 4 and not result.get("retry")


def test_worker_only_refreshes_due_rotating_links(parsed, monkeypatch):
    client, sessions, _, doc, evidence = parsed
    article = client.post("/api/admin/articles", json={"event_key": "seeq-refresh", "content": full_content(evidence["id"])}).json()
    client.post(f"/api/admin/articles/{article['id']}/publish", json={"expected_revision": article["revision"], "evidence_reviewed": True})
    monkeypatch.setattr(figure_worker, "SessionLocal", sessions)
    state = {"status": "references", "revision": media.FIGURE_REVISION - 1, "checked_at": now().isoformat(),
             "links": [{"source_url": PAGE, "caption": "原文截图，位于工作台段落之后"}]}
    monkeypatch.setattr(figure_worker, "read_document_images", lambda _: state)
    assert [item.id for item in figure_worker.next_documents(2)] == [doc["id"]]
    state.update(refresh_publisher_images=True, revision=media.FIGURE_REVISION)
    assert not figure_worker.next_documents(2)
    state["checked_at"] = (now() - timedelta(hours=25)).isoformat()
    assert [item.id for item in figure_worker.next_documents(2)] == [doc["id"]]
    state["refresh_publisher_images"] = False
    assert not figure_worker.next_documents(2)
