from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import time
from urllib.parse import urlsplit

from PIL import Image
import pytest

from app import article_images as media, reader_figures


SEEQ = "https://www.seeq.com/resources/blog/how-mining-and-metals-companies-can-optimize-critical-minerals-operations/"
AMESA = ("https://www.amesa.com/articles/amesa-launches-autonomystack-to-bring-trusted-ai-autonomy-"
         "to-critical-industrial-operations-and-supply-chains")


def reviewed_html(url, review, *, other_section=False, og=True, canonical=None, use_cdn=False):
    asset = review["asset"]
    if "seeq.com" in url:
        shown = asset
        if use_cdn:
            shown = asset.replace("https://", "https://cdn-ilfamnp.nitrocdn.com/dYNyLkptyHOwReENgaawZGlaOYdhwjFJ/"
                                  "assets/images/optimized/rev-cb09478/")
        body = f'<div class="post-featured-image"><img class="wp-post-image" nitro-lazy-src="{shown}"></div>'
    else:
        body = f'<div data-framer-name="Founder Story"><img src="{asset}"></div>'
    if other_section:
        body = f'<aside>{body}</aside>'
    meta = f'<meta property="og:image" content="{asset}">' if og else ""
    return f'<head><link rel="canonical" href="{canonical or url}">{meta}</head><body>{body}</body>'.encode()


def raster(size, color, compression=6):
    data = BytesIO()
    Image.new("RGBA", size, color=color).save(data, format="PNG", compress_level=compression)
    return data.getvalue()


@pytest.mark.parametrize("url", [SEEQ, AMESA])
def test_reviewed_original_requires_archive_live_and_exact_file(monkeypatch, url):
    review = media._reviewed_originals()[url]
    archived = reviewed_html(url, review)
    live = reviewed_html(url, review)
    valid = raster(review["dimensions"], "white")
    changed = raster(review["dimensions"], "gray")
    with Image.open(BytesIO(valid)) as image:
        pixel_digest = sha256(image.convert("RGBA").tobytes()).hexdigest()
    monkeypatch.setattr(media, "_reviewed_originals", lambda: {url: {
        **review, "sha256": sha256(valid).hexdigest(), "rgba_sha256": pixel_digest,
    }})
    responses = {url: live, review["asset"]: valid}
    calls = []

    def download(address, **options):
        calls.append(address)
        assert options["origin"] == urlsplit(address).netloc
        if isinstance(responses[address], Exception):
            raise responses[address]
        return responses[address], "text/html" if address == url else "image/png", address

    monkeypatch.setattr(media, "download", download)

    def collect(raw, previous=None):
        result = {"images": [], "links": []}
        media._html(raw, url, time.monotonic() + 5, result, previous)
        return result

    manifest = collect(archived)
    assert calls == [url, review["asset"]]
    assert manifest["refresh_publisher_images"] and manifest["preview_verified_at"][review["asset"]]
    assert not manifest["images"] and "supplemental_links" not in manifest
    monkeypatch.setattr(reader_figures, "read_document_images", lambda _: manifest)
    ref, = reader_figures.reader_figures("article", ["document"])["image_references"]
    assert (ref["preview_url"], ref["preview_kind"], ref["source_url"]) == (review["asset"], "raster", url)
    assert ref["caption"] == review["caption"]

    reencoded = raster(review["dimensions"], "white", compression=1)
    assert reencoded != valid
    responses[review["asset"]] = reencoded
    assert collect(archived, manifest)["links"] == manifest["links"]
    for changed_raster in (raster(review["dimensions"], (255, 255, 255, 254)),
                           raster(review["dimensions"][::-1], "white")):
        responses[review["asset"]] = changed_raster
        assert "preview_url" not in collect(archived, manifest)["links"][0]
    responses[review["asset"]] = changed
    unavailable = collect(archived, manifest)
    assert "preview_url" not in unavailable["links"][0]
    assert unavailable["unavailable_previews"][0]["source_url"] == url
    responses[review["asset"]] = media.ImportFailure("来源返回 HTTP 503")
    retry = collect(archived, manifest)
    assert retry["retry"] and retry["links"] == manifest["links"]
    assert retry["preview_verified_at"] == manifest["preview_verified_at"]
    responses[url] = media.ImportFailure("来源返回 HTTP 503")
    responses[review["asset"]] = valid
    retry = collect(archived, manifest)
    assert retry["retry"] and retry["preview_verified_at"] == manifest["preview_verified_at"]
    expired = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    assert "preview_url" not in collect(archived, {**manifest, "preview_verified_at": {review["asset"]: expired}})["links"][0]
    responses[review["asset"]] = changed
    assert "preview_url" not in collect(archived, manifest)["links"][0]
    responses[review["asset"]] = media.ImportFailure("来源返回 HTTP 404")
    assert "preview_url" not in collect(archived, manifest)["links"][0]
    for bad in (reviewed_html(url, review, other_section=True), reviewed_html(url, review, og=False),
                reviewed_html(url, review, canonical=url + "-other")):
        responses[url] = bad
        calls.clear()
        assert "preview_url" not in collect(archived, manifest)["links"][0]
        assert calls == [url]
        assert collect(bad)["links"] == [] and calls == [url]


def test_unreviewed_article_with_same_title_image_is_not_eligible(monkeypatch):
    other_url = "https://www.amesa.com/articles/another-article"
    review = media._reviewed_originals()[AMESA]
    monkeypatch.setattr(media, "_fetch", lambda *args, **kwargs: pytest.fail("unreviewed article"))
    result = {"images": [], "links": []}
    media._html(reviewed_html(other_url, review), other_url, time.monotonic() + 5, result)
    assert not result["images"] and not result["links"]
    assert result["review_candidates"][0]["source_url"] == other_url
    assert result["review_candidates"][0]["asset"] == review["asset"]
    for bad in (reviewed_html(other_url, review, other_section=True),
                reviewed_html(other_url, review, canonical=AMESA), reviewed_html(other_url, review, og=False)):
        result = {"images": [], "links": []}
        media._html(bad, other_url, time.monotonic() + 5, result)
        assert "review_candidates" not in result


def test_live_declared_cdn_retains_reviewed_identity_and_updates_reader(monkeypatch):
    review = media._reviewed_originals()[SEEQ]
    archived = reviewed_html(SEEQ, review)
    live = reviewed_html(SEEQ, review, use_cdn=True)
    calls = []

    def raster(url, dimensions, deadline, file_hash, pixel_hash):
        calls.append(url)
        assert pixel_hash == review["rgba_sha256"] and file_hash == review["sha256"]
        if url == review["asset"]:
            raise media.ImportFailure("来源返回 HTTP 403")
        return True

    monkeypatch.setattr(media, "_fetch", lambda *args, **kwargs: live)
    monkeypatch.setattr(media, "_publisher_raster", raster)
    result = {"images": [], "links": []}
    media._html(archived, SEEQ, time.monotonic() + 5, result)
    assert len(calls) == 1 and urlsplit(calls[0]).hostname == "cdn-ilfamnp.nitrocdn.com"
    assert result["links"][0]["preview_url"] == calls[0] and not result.get("retry")
