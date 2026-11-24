import time

import pytest
from bs4 import BeautifulSoup

from app import article_images


PAGE = "https://www.emqx.com/en/blog/test"
ASSETS = "https://assets.emqx.com/images/"


def figures(body, page=PAGE):
    return article_images._html_figures(BeautifulSoup(f"<article>{body}</article>", "html.parser"), page)


@pytest.mark.parametrize("field", ["srcset", "data-srcset", "nitro-lazy-srcset"])
def test_srcset_without_real_src_reaches_existing_preview(field):
    paper = "https://arxiv.org/html/2611.12345v1/"
    body = f"""<article><figure><img alt="Dashboard screenshot" src="data:image/svg+xml,empty"
        {field}="data:image/png;base64,AAAA 1w, large.png 2560w,
        medium.png 1024w, small.png 320w"></figure></article>"""
    result = {"images": [], "links": []}
    article_images._html(body.encode(), paper, time.monotonic() + 5, result)
    assert result["links"] == [{
        "caption": "Dashboard screenshot", "source_url": paper,
        "preview_url": paper + "medium.png", "preview_kind": "raster",
    }]


@pytest.mark.parametrize("field", ["src", "data-src", "data-lazy-src", "nitro-lazy-src"])
def test_declared_single_url(field):
    row, = figures(f'<img alt="Process dashboard" {field}="/charts/overview.png">')
    assert row["asset_candidates"] == [row["asset"]] == ["https://www.emqx.com/charts/overview.png"]


def test_selects_mobile_picture_variant_and_keeps_declared_fallback():
    row, = figures(f"""<figure><picture>
        <source type="image/avif" srcset="{ASSETS}alternate.avif 1024w">
        <source media="(min-width: 960px)" srcset="{ASSETS}desktop.png 1024w">
        <source type="image/webp" media="screen and (max-width: 760px)"
            srcset="{ASSETS}chart-512.webp 1x, {ASSETS}chart-1024.webp 2x">
        <img data-lazy-src="{ASSETS}full.png" src="/transparent.gif">
        </picture><figcaption>Dashboard screenshot</figcaption></figure>""")
    assert not row["ambiguous"]
    assert row["asset_candidates"] == [
        ASSETS + "full.png", ASSETS + "chart-1024.webp", ASSETS + "chart-512.webp",
    ]
    assert row["asset"] == row["asset_candidates"][0]


def test_comma_in_url_and_undescribed_alternatives_do_not_create_phantom_images():
    row, = figures('<img alt="Dashboard screenshots" srcset="chart,w=1024.png 1024w, backup.png, full.png">')
    assert row["asset_candidates"] == [
        "https://www.emqx.com/en/blog/" + name for name in ("chart,w=1024.png", "backup.png", "full.png")
    ]


def test_skips_decorations_outside_content_and_rejects_multiple_figures_as_one():
    rows = figures("""<header><img alt="Workflow diagram" src="/nav.png"></header>
        <p hidden><img alt="Workflow diagram" src="/hidden.png"></p>
        <noscript><img alt="Workflow diagram" src="/duplicate.png"></noscript>
        <img alt="Dashboard screenshot" width="1" height="1" src="/event">
        <img alt="Dashboard screenshot" src="/icons/brand-logo.png">
        <figure><img srcset="/alpha.png 1024w"><img src="/beta.png">
        <figcaption>Dashboard screenshot</figcaption></figure>""")
    assert [row["asset"].split("/")[-1] for row in rows] == ["alpha.png", "beta.png"]
    assert all(row["ambiguous"] for row in rows)


UUID = "38ea57b1-a96b-466f-a4c5-12c8bf68e213"
NAME = "Electronics-Factory-Erlangen-12.jpg"
ZOOM = f"https://assets.new.siemens.com/siemens/assets/api/uuid:{UUID}/{NAME}"
PRESS = "https://press.siemens.com/global/en/pressrelease/test"
ASSET = f"""<div class="asset"><div class="imgHolder"><div class="inner">
    <div class="toolbar" data-url="{ZOOM}"><a data-action="zoom" href="{ZOOM}">Zoom</a>
    <a data-action="download" href="{ZOOM}?download=true">Download</a></div>
    <img data-target="src" data-name="{NAME}" data-uuid="{UUID}" width="1200"></div></div>
    <p class="img-capture">Fully automated production line</p></div>"""


def test_zoom_belongs_to_same_single_image_and_caption():
    row, = figures(ASSET, PRESS)
    assert row["asset_candidates"] == [row["asset"]] == [ZOOM]
    assert row["caption"] == "Fully automated production line"
    assert not row["ambiguous"]


@pytest.mark.parametrize("bad", [
    ASSET.replace('data-action="zoom"', 'data-action="download"'),
    ASSET.replace(f'data-uuid="{UUID}"', 'data-uuid="aaaaaaaa-1111-2222-3333-bbbbbbbbbbbb"'),
    ASSET.replace(f'data-name="{NAME}"', 'data-name="another-photo.jpg"'),
    ASSET.replace('class="img-capture"', 'class="related-link"'),
    ASSET.replace('<img data-target', '<img src="/a.jpg"><img data-target'),
    ASSET.replace(f'data-url="{ZOOM}"', 'data-url="/another-photo.jpg"'),
])
def test_ignores_unrelated_or_ambiguous_zoom_links(bad):
    assert not figures(bad, PRESS)
