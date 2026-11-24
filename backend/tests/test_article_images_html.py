import time

import pytest

from app import article_images as media


def test_wordpress_uncaptioned_workbench_screenshot_links_to_source(monkeypatch):
    source = "https://example.org/workbench"
    cloud_image = "https://cdn.example.org/optimized/Screenshot-2026-11-10-at-1.19.45-PM-scaled.png"
    body = f"""
        <head><title>Capture</title><meta name="author" content="Team"></head>
        <article><h1>Capture</h1><div class="post-body">
        <p>Capture brings that moment of explanation into Seeq Workbench. Add callouts in the active view.</p>
        <figure class="wp-block-image"><img id="temporary-cdn-id" alt=""
            nitro-lazy-src="{cloud_image}" src="data:image/svg+xml,placeholder"></figure>
        <p>View a Capture in Workbench.</p>
        <figure class="wp-block-image"><img src="/Blog-Quote-1024x230.png"></figure>
        <p>Subscribe to the newsletter.</p>
        <figure class="wp-block-image"><img src="/Screenshot-2026-11-10-other.png"></figure>
        </div><p>View a Capture in Workbench.</p>
        <figure class="wp-block-image"><img src="/Screenshot-related.png"></figure></article>
    """
    monkeypatch.setattr(media, "_fetch", lambda *_: pytest.fail("unexpected fetch"))
    result = {"images": [], "links": []}
    media._html(body.encode(), source, time.monotonic() + 5, result)
    assert result == {
        "images": [],
        "links": [
            {
                "caption": "原文截图，位于“Capture brings that moment of explanation into Seeq Workbench.”段落之后",
                "source_url": source,
            }
        ],
    }


def test_svg_object_exposes_only_the_numbered_figure_anchor(monkeypatch):
    page = "https://example.org/research"
    body = """
        <head><meta name="author" content="Researchers">
        <link rel="license" href="https://creativecommons.org/licenses/by/4.0/"></head>
        <article><figure class="ltx_figure" id="S3.F1">
        <object data="fig-f1-1.svg" type="image/svg+xml"></object>
        <figcaption><span>Figure 1:</span> Construction of the spiral plots.</figcaption></figure>
        <figure id="S4.F5"><object data="https://other.example.org/foreign.svg"
         src="/misleading.png" type="image/svg+xml"></object>
        <figcaption>Figure 5: Missing data in the spiral.</figcaption></figure>
        <figure id="aside"><object data="image.svg" type="image/svg+xml"></object>
        <figcaption>Download our software</figcaption></figure>
        <figure><object data="no-anchor.svg" type="image/svg+xml"></object>
        <figcaption>Figure 6: Another result.</figcaption></figure>
        </article>
    """
    monkeypatch.setattr(media, "_fetch", lambda *_: pytest.fail("SVG object must not be fetched"))
    result = {"images": [], "links": []}
    media._html(body.encode(), page, time.monotonic() + 5, result)
    assert result["images"] == []
    assert {ref["source_url"]: ref["caption"] for ref in result["links"]} == {
        page + "#S3.F1": "Figure 1: Construction of the spiral plots.",
        page + "#S4.F5": "Figure 5: Missing data in the spiral.",
    }
