import json
import socket
from io import BytesIO

import pytest
from reportlab.pdfgen import canvas

from app import extraction
from app.extraction import ImportFailure, canonical_url, download, parse_document, public_address
from app.collection import PlanInput
from app.config import PROJECT_ROOT, settings
from conftest import HTML


def test_html_date_unknown_table_and_navigation():
    result = parse_document(HTML, "text/html")
    assert result["published_date"] is None
    assert any("日期" in w for w in result["warnings"])
    assert "Navigation" not in str(result["blocks"])
    assert result["blocks"][2]["rows"][1] == ["157 rpm", "1 of 3 tests detected"]


def test_original_date_not_collection_date():
    html = HTML.replace(
        b"<title>", b'<meta property="article:published_time" content="2025-06-20T10:00:00Z"><title>'
    )
    assert str(parse_document(html, "text/html")["published_date"]) == "2025-06-20"


def test_pdf_page_location_and_limit_warning():
    stream = BytesIO()
    pdf = canvas.Canvas(stream)
    pdf.drawString(60, 700, "Bearing experiment: 400 Hz sampling under fixed speed conditions.")
    pdf.showPage()
    pdf.drawString(60, 700, "Conclusion: tests remain limited to a small number of specimens.")
    pdf.save()
    result = parse_document(stream.getvalue(), "application/pdf")
    assert [b["page"] for b in result["blocks"]] == [1, 2]
    assert "400 Hz" in result["blocks"][0]["text"]
    assert any("表格" in w for w in result["warnings"])


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.org/file",
        "https://user:pass@example.org",
        "https://example.org:8080/file",
    ],
)
def test_invalid_link_rejected(url):
    with pytest.raises(ImportFailure):
        canonical_url(url)


@pytest.mark.parametrize("ip", ["127.0.0.1", "192.168.0.128", "169.254.169.254", "::1", "100.64.0.1"])
def test_private_dns_rejected(monkeypatch, ip):
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80))]
    )
    with pytest.raises(ImportFailure, match="内网"):
        public_address("source.example", 80)


def test_redirect_to_private_address_rejected(monkeypatch):
    calls = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **kw: [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1" if host == "internal.example" else "8.8.8.8", 80),
            )
        ],
    )

    class RedirectConnection:
        def __init__(self, *a, **kw):
            pass

        def request(self, *a, **kw):
            calls.append("request")

        def getresponse(self):
            return self

        status = 302

        def getheader(self, name):
            return "http://internal.example/secret"

        def close(self):
            pass

    monkeypatch.setattr(extraction.http.client, "HTTPConnection", RedirectConnection)
    with pytest.raises(ImportFailure, match="内网"):
        download("http://public.example/paper")
    assert calls == ["request"]


def test_public_dns_mode_still_rejects_private_targets(monkeypatch):
    monkeypatch.setattr(settings, "dns_mode", "cloudflare")
    monkeypatch.setattr(extraction, "doh_addresses", lambda _: ["192.168.0.10"])
    with pytest.raises(ImportFailure, match="内网"):
        public_address("source.example", 443)
    with pytest.raises(ImportFailure, match="内网"):
        public_address("127.0.0.1", 443)
    monkeypatch.setattr(extraction, "doh_addresses", lambda _: ["8.8.8.8"])
    assert public_address("source.example", 443) == "8.8.8.8"


def test_leaf_div_article_body_and_publication_date():
    html = b"""<html><head><title>Factory planning</title>
    <meta name="dc:date.created" content="2026-10-19T00:00:00+00:00">
    <meta name="dc:date.modified" content="2026-11-03T00:00:00+00:00"></head>
    <body><article class="c2-ct-press-release"><div><div>When new orders arrive, the agent creates scenarios and validates proposals in a digital twin.</div>
    <div><p>Existing paragraph: costs are vendor claims rather than independent validation.</p></div>
    <div>Short label</div></div></article></body></html>"""
    result = parse_document(html, "text/html")
    assert result["published_date"].isoformat() == "2026-10-19"
    assert len(result["blocks"]) == 2
    assert "When new orders" in result["blocks"][0]["text"]
    assert result["parser_version"] == "v7"


def test_pdf_explicit_publication_date():
    stream = BytesIO()
    pdf = canvas.Canvas(stream)
    pdf.drawString(60, 700, "Published: 23 October 2026")
    pdf.drawString(60, 680, "Full bearing experiment with a healthy reference and seeded defects.")
    pdf.save()
    result = parse_document(stream.getvalue(), "application/pdf")
    assert result["published_date"].isoformat() == "2026-10-23"
    assert not any("日期保持未知" in w for w in result["warnings"])


def test_reparse_keeps_previously_cited_version(parsed, monkeypatch):
    from app import worker
    from app.models import DocumentVersion, Evidence

    client, sessions, _, document, evidence = parsed
    monkeypatch.setattr(extraction, "PARSER_VERSION", "test-next")
    with sessions() as db:
        newer = worker.store_document(db, HTML, "text/html", document["final_url"])
        db.commit()
        assert newer.id != document["id"]
        assert newer.content_hash == document["content_hash"]
        assert db.get(Evidence, evidence["id"]).document_version_id == document["id"]
        assert db.get(DocumentVersion, document["id"]).blocks == document["blocks"]
        repeated = worker.store_document(db, HTML, "text/html", document["final_url"])
        assert repeated.id == newer.id


def test_generic_resource_created_date_is_not_publication_date():
    html = HTML.replace(b"<title>", b'<meta name="dc:date.created" content="2026-10-19"><title>')
    assert parse_document(html, "text/html")["published_date"] is None


def test_arxiv_abstract_scope_and_original_date():
    raw = b"""<html><head><title>[2611.02802] Old title</title><meta name="citation_arxiv_id" content="2611.02802"><meta name="citation_title" content="Controlled time series"><meta name="citation_date" content="2026/11/02"><meta name="citation_online_date" content="2026/11/03"></head><body><p>Unrelated donation navigation text</p><blockquote class="abstract"><span>Abstract:</span> Synthetic sequences are evaluated across five frequencies against classical forecasting methods.</blockquote><p>Submitted on 2 November 2026; revised 3 November 2026</p></body></html>"""
    result = parse_document(raw, "text/html")
    assert result["published_date"].isoformat() == "2026-11-02"
    assert result["title"] == "Controlled time series"
    assert len(result["blocks"]) == 1
    assert "donation" not in result["blocks"][0]["text"]
    assert any("摘要" in w for w in result["warnings"])
    with pytest.raises(ImportFailure, match="缺少摘要"):
        parse_document(raw.replace(b'class="abstract"', b'class="missing"'), "text/html")


def test_related_article_card_outside_main_is_not_the_original_body():
    html = b"""<html><head><title>Industrial platform release</title></head><body>
    <article><p>Another product's teaser must not become this page's original.</p></article>
    <main><p>This release adds reusable asset models and topic mappings for plant data.</p>
    <p>Existing instances require explicit upgrade before applying the new model.</p></main>
    </body></html>"""
    from app.extraction import parse_document

    parsed = parse_document(html, "text/html")
    body = " ".join(b["text"] for b in parsed["blocks"])
    assert "asset models" in body and "explicit upgrade" in body
    assert "teaser" not in body
    assert parsed["parser_version"] == "v7"


def test_article_inside_main_remains_the_body():
    html = b"""<html><body><main><p>Directory explanation should not enter the article.</p>
    <article><p>The actual industrial article contains a concrete description of its new capabilities.</p></article>
    </main></body></html>"""
    from app.extraction import parse_document

    body = " ".join(b["text"] for b in parse_document(html, "text/html")["blocks"])
    assert "actual industrial article" in body
    assert "Directory explanation" not in body


def test_pdf_reading_order_does_not_interleave_two_columns():
    stream = BytesIO()
    pdf = canvas.Canvas(stream)
    pdf.drawString(40, 740, "Left column begins the reported method.")
    pdf.drawString(40, 720, "Left column continues with its experiment.")
    pdf.drawString(330, 740, "Right column begins the limitations.")
    pdf.drawString(330, 720, "Right column continues with the appendix.")
    pdf.save()
    parsed = parse_document(stream.getvalue(), "application/pdf", pdf_reading_order=True)
    text = parsed["blocks"][0]["text"]
    assert text.index("Left column continues") < text.index("Right column begins")


def test_verified_domestic_article_dates_not_updated_timestamp():
    raw = b"""<html><head><title>Product</title><meta property="og:updated_time" content="2026-11-10T14:00:00Z"></head>
    <body><article><h1>Product release</h1><p class="gb-text-e3756217">2026-11-04 / News</p><p>Capabilities and limits of the new product.</p></article></body></html>"""
    assert (
        str(
            parse_document(raw, "text/html", final_url="https://www.taosdata.com/news/1.html")[
                "published_date"
            ]
        )
        == "2026-11-04"
    )
    assert (
        parse_document(raw, "text/html", final_url="https://another.example/news")["published_date"] is None
    )
    assert (
        parse_document(
            raw.replace(b"gb-text-e3756217", b"unrelated"),
            "text/html",
            final_url="https://www.taosdata.com/news/1.html",
        )["published_date"]
        is None
    )
    supcon = raw.replace(
        b'<p class="gb-text-e3756217">2026-11-04 / News</p>',
        b'<div class="time font16 marginT10">2026-11-04</div>',
    )
    assert (
        str(
            parse_document(supcon, "text/html", final_url="https://www.supcon.com/news/1.html")[
                "published_date"
            ]
        )
        == "2026-11-04"
    )


def test_trendminer_release_uses_article_text_inside_header():
    url = "https://www.trendminer.com/news/release"
    raw = b'<main><header><div class="news-item_press-release-body_content"><div class="w-richtext"><p>New release can compare batch performance across production periods.</p></div></div></header><p>Newsletter</p></main>'
    result = parse_document(raw, "text/html", final_url=url)
    assert [b["text"] for b in result["blocks"]] == ["New release can compare batch performance across production periods."]
    with pytest.raises(ImportFailure, match="TrendMiner"):
        parse_document(b"<main>Subscribe to a newsletter for latest updates.</main>", "text/html", final_url=url)


def test_siemens_release_reads_article_sections_not_navigation():
    raw = b"""<main><p>{"navigation": "shared by every page"}</p></main>
    <article class="c2-ct-press-release"><noscript><p>This page requires JavaScript.</p></noscript>
    <div><p>Please use another Browser to view this page.</p></div>
    <section class="Intro Press Release"><p>Fischer Sports connects ski design and manufacturing data.</p></section>
    <section class="container Row"><p>Variant design time was cut by up to 80 percent.</p></section>
    <section class="container Row VisibleCols2"><p>For this press release PDF Download</p></section></article>"""
    url = "https://press.siemens.com/global/en/pressrelease/fischer"
    assert [b["text"] for b in parse_document(raw, "text/html", final_url=url)["blocks"]] == [
        "Fischer Sports connects ski design and manufacturing data.",
        "Variant design time was cut by up to 80 percent.",
    ]
    with pytest.raises(ImportFailure, match="正文区域"):
        parse_document(b"<main><p>Navigation only, no article sections.</p></main>", "text/html", final_url=url)


def test_trendminer_resource_uses_displayed_date_and_body():
    raw = b"""<script type="application/ld+json">{"@type":"BlogPosting","datePublished":"2026-12-21T14:21:48Z"}</script>
    <main><header><div class="blog-post-header1_date-wrapper"><div class="text-weight-semibold">%s</div></div>
    <div class="text-rich-text w-richtext"><p>The buffer tank overflowed above a certain basis weight.</p></div></header>
    <article><p>Related: another customer story card.</p></article></main>"""
    url = "https://www.trendminer.com/resources/tank"
    parsed = parse_document(raw % b"December 17, 2026", "text/html", final_url=url)
    assert str(parsed["published_date"]) == "2026-12-17"
    assert [b["text"] for b in parsed["blocks"]] == ["The buffer tank overflowed above a certain basis weight."]
    assert parse_document(raw % b"5 min read", "text/html", final_url=url)["published_date"] is None


@pytest.mark.parametrize(
    ("url", "markup"),
    [
        ("https://www.timecho.com/blog/a", "<header><time>2026年12月7日</time></header>"),
        (
            "https://www.cosmoplat.com/news-detail/1",
            '<div class="article-meta"><span class="article-date">2026-12-07</span></div>',
        ),
        (
            "https://www.luculent.net/pc/newsdetail?id=1",
            '<div class="pain_spot"><div class="sub_text"><span>行业动态</span><span>2026.12.07</span><span>煤机</span></div></div>',
        ),
        (
            "https://www.hollysys.com/about-us/news/1",
            '<div class="nllw_ri_time"><p>2026.12.07</p></div>',
        ),
    ],
)
def test_domestic_article_displayed_dates(url, markup):
    raw = f"<body>{markup}<div class='pain_content page_cont_le_top'><p>工厂项目的正文内容，说明实施范围、接入的设备数量、上线后的运行结果，以及仍然需要人工处理的环节。</p></div></body>".encode()
    assert str(parse_document(raw, "text/html", final_url=url)["published_date"]) == "2026-12-07"


def test_fixed_source_configs_are_valid_and_unique():
    configs = json.loads((PROJECT_ROOT / "configs/fixed-sources.json").read_text())
    plans = [PlanInput.model_validate(item) for item in configs]
    assert len({plan.name for plan in plans}) == len(plans)


def test_case_sites_read_body_without_archive_or_related_cards():
    page = b"""<body><ul><li>News All December 2026 November 2026 October 2026</li></ul>
    <div class="post-content resource-article__body"><p>The crusher settings were predicted before the ore type changed.</p></div>
    <div class="related"><p>Another resource card that belongs to a different case study.</p></div></body>"""
    for url in ("https://im-mining.com/2026/12/21/crusher", "https://www.uptimeai.com/resources/crusher"):
        blocks = parse_document(page, "text/html", final_url=url)["blocks"]
        assert [b["text"] for b in blocks] == ["The crusher settings were predicted before the ore type changed."]
