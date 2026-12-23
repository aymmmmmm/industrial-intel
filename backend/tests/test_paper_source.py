from datetime import date
from io import BytesIO
from types import SimpleNamespace

import pytest
from reportlab.pdfgen import canvas

from app.paper_source import resolve_paper, paper_identity, parse_full_html, PARSER_VERSION
from app.extraction import ImportFailure
from app.generation import source_snapshot, GenerationInput
from app.codex_provider import GenerationFailure
from app import worker

ABS = b'<meta name="citation_arxiv_id" content="2611.05325"><meta name="citation_title" content="Test Paper"><meta name="citation_date" content="2026/11/03"><blockquote class="abstract">This abstract alone cannot support the experimental details of the paper.</blockquote>'
URL = "https://arxiv.org/abs/2611.05325"
FULL = (
    '<article class="ltx_document"><h1>Test Paper</h1><section id="S1"><h2>Methods</h2><div class="ltx_para"><p>'
    + "training method and experiments. " * 45
    + '<math alttext="L=96">duplicate math L=96</math></p></div><table><tr><th>Model</th><th>MSE</th></tr><tr><td>Proposed</td><td>0.5</td></tr></table></section><section id="A1"><h2>Appendix</h2><p>Negative result: routing does not improve every dataset.</p></section></article>'
).encode()


def test_resolve_full_html_keeps_date_appendix_math_and_table():
    calls = []

    def fetch(url):
        calls.append(url)
        return FULL, "text/html", url + "v1"

    raw, media, url, parsed = resolve_paper(URL, (ABS, "text/html", URL), fetch)
    assert calls == ["https://arxiv.org/html/2611.05325"]
    assert parsed["published_date"] == date(2026, 11, 3)
    assert parsed["parser_version"] == PARSER_VERSION
    text = " ".join(b["text"] for b in parsed["blocks"])
    assert text.count("L=96") == 1 and "Negative result" in text
    assert "Proposed | 0.5" in text
    assert not any("仅提取" in w for w in parsed["warnings"])


def test_pdf_fallback_does_not_fallback_to_abstract():
    stream = BytesIO()
    pdf = canvas.Canvas(stream)
    for i in range(35):
        pdf.drawString(
            40, 780 - i * 20, "Full paper experimental evidence with negative results and test conditions."
        )
    pdf.save()
    calls = []

    def fetch(url):
        calls.append(url)
        if "/html/" in url:
            raise ImportFailure("HTML unavailable")
        return stream.getvalue(), "application/pdf", url

    _, media, _, parsed = resolve_paper(URL, (ABS, "text/html", URL), fetch)
    assert len(calls) == 2 and media == "application/pdf"
    assert parsed["blocks"][0]["page"] == 1 and parsed["published_date"] == date(2026, 11, 3)
    with pytest.raises(ImportFailure, match="未降级为摘要"):
        resolve_paper(URL, (ABS, "text/html", URL), lambda url: (ABS, "text/html", url))


def test_wrong_paper_or_version_rejected():
    for target in [
        "https://arxiv.org/html/2611.99999v1",
        "https://arxiv.org/html/2611.05325v2",
        "https://evil.example/html/2611.05325v1",
    ]:
        with pytest.raises(ImportFailure, match="未降级为摘要"):
            resolve_paper(URL + "v1", (ABS, "text/html", URL + "v1"), lambda url: (FULL, "text/html", target))


def test_paper_identity_across_formats_and_versions():
    from app.schemas import ArticleCreate, ArticleContent

    for url in [
        URL,
        URL + "v1",
        "https://arxiv.org/html/2611.05325v2",
        "https://arxiv.org/pdf/2611.05325.pdf",
    ]:
        assert paper_identity(url) == URL
        assert (
            ArticleCreate(
                event_key=url, content=ArticleContent(title="test", category="timeseries")
            ).event_key
            == URL
        )
    assert paper_identity("https://evil.example/abs/2611.05325") != "https://arxiv.org/abs/2611.05325"


def test_old_abstract_rejected_fulltext_kept_and_preprint_nature():
    parsed = parse_full_html(FULL)
    version = SimpleNamespace(id="doc", final_url="https://arxiv.org/html/2611.05325v1", **parsed)
    data = GenerationInput(
        document_version_id="doc",
        category="timeseries",
        publisher="arXiv",
        nature="abstract",
        request_key="test-fulltext",
    )
    source = source_snapshot(version, data)
    assert source["nature"] == "preprint" and source["coverage"] == "fulltext"
    assert source["blocks"] == parsed["blocks"]
    version.parser_version = "v4"
    with pytest.raises(GenerationFailure, match="重新导入"):
        source_snapshot(version, data)


def test_actual_import_worker_uses_fulltext_and_records_failures(admin, monkeypatch):
    client, _, _ = admin
    monkeypatch.setattr(worker, "download", lambda url: (ABS if "/abs/" in url else FULL, "text/html", url))
    task = client.post("/api/admin/imports", json={"url": URL, "request_key": "fulltext-worker"}).json()
    worker.import_document.run(task["id"])
    result = client.get("/api/admin/imports").json()["items"][0]
    assert result["status"] == "succeeded"
    doc = client.get("/api/admin/documents/" + result["version_id"]).json()
    assert doc["parser_version"] == PARSER_VERSION and "/html/" in doc["final_url"]
    monkeypatch.setattr(worker, "download", lambda url: (ABS, "text/html", url))
    task = client.post("/api/admin/imports", json={"url": URL, "request_key": "fulltext-failure"}).json()
    worker.import_document.run(task["id"])
    result = client.get("/api/admin/imports").json()["items"][0]
    assert result["status"] == "failed" and "未降级为摘要" in result["error"]


def test_evidence_alignment_restores_only_exact_words_and_unique_source():
    from app.generation import align_evidence, GeneratedEvidence

    blocks = {
        "block-1": {"text": "Stage\u00a02 learns\nfrom training endpoints."},
        "block-2": {"text": "Other experiment."},
    }
    evidence = GeneratedEvidence(
        key="e1",
        block_id="block-1",
        quote="Stage 2 learns from training endpoints.",
        claim="原文事实",
        conditions="",
    )
    align_evidence(evidence, blocks)
    assert evidence.quote == blocks["block-1"]["text"]
    evidence.block_id = "block-2"
    align_evidence(evidence, blocks)
    assert evidence.block_id == "block-1"
    evidence.quote = "Stage 2 learns from test endpoints."
    align_evidence(evidence, blocks)
    assert evidence.quote not in blocks["block-1"]["text"]
    evidence.block_id = "missing"
    evidence.quote = "Other experiment."
    blocks["block-3"] = blocks["block-2"].copy()
    align_evidence(evidence, blocks)
    assert evidence.block_id == "missing"


@pytest.mark.parametrize(
    "kind, text, block_id, expected",
    [
        ("paragraph", "See Appendix H .", "block-1", "See Appendix H ."),
        ("paragraph", "See Appendix H\n. For more detail, read the report.", "block-1", "See Appendix H\n."),
        ("paragraph", "See Appendix H .5", "block-1", None),
        ("paragraph", "see Appendix H .", "block-1", None),
        ("paragraph", "See Appendix (H) .", "block-1", None),
        ("paragraph", "See Appendix H . See Appendix H .", "block-1", None),
        ("paragraph", "See Appendix H .", "missing", None),
        ("table", "See Appendix H .", "block-1", None),
    ],
)
def test_evidence_alignment_restores_only_unique_paragraph_sentence_ending(kind, text, block_id, expected):
    from app.generation import align_evidence, GeneratedEvidence

    evidence = GeneratedEvidence(
        key="e1", block_id=block_id, quote="See Appendix H.", claim="原文事实", conditions=""
    )
    align_evidence(evidence, {"block-1": {"kind": kind, "text": text}})
    assert evidence.block_id == block_id
    if expected:
        assert evidence.quote == expected and evidence.quote in text
    else:
        assert evidence.quote == "See Appendix H." and evidence.quote not in text


def test_phm_public_pdf_fulltext_and_metadata():
    stream = BytesIO()
    pdf = canvas.Canvas(stream)
    for i in range(30):
        pdf.drawString(
            40, 780 - i * 20, "Methods experiments vibration conditions industrial machine test results."
        )
    pdf.save()
    url = "https://papers.phmsociety.org/index.php/ijphm/article/view/4735"
    pdf_url = "https://papers.phmsociety.org/index.php/ijphm/article/download/4735/2989"
    meta = f'<meta name="citation_title" content="PHM study"><meta name="citation_date" content="2026/09/11"><meta name="citation_pdf_url" content="{pdf_url}">'.encode()
    _, _, resolved, parsed = resolve_paper(
        url, (meta, "text/html", url), lambda u: (stream.getvalue(), "application/pdf", u)
    )
    assert resolved == pdf_url and paper_identity(resolved) == url
    assert parsed["parser_version"] == "phm-fulltext-v2" and parsed["published_date"] == date(2026, 9, 11)
    version = SimpleNamespace(id="doc", final_url=pdf_url, **parsed)
    data = GenerationInput(
        document_version_id="doc",
        category="phm",
        publisher="IJPHM",
        nature="abstract",
        request_key="phm-fulltext-test",
    )
    assert source_snapshot(version, data)["nature"] == "paper"
    version.parser_version = "v4"
    with pytest.raises(GenerationFailure):
        source_snapshot(version, data)
    with pytest.raises(ImportFailure):
        resolve_paper(
            url,
            (meta.replace(b"4735/2989", b"9999/2989"), "text/html", url),
            lambda u: pytest.fail("wrong PDF must not fetch"),
        )


def test_arxiv_pdf_uses_reading_order_and_keeps_old_fulltext_compatible():
    from app.paper_source import PDF_PARSER_VERSION

    stream = BytesIO()
    pdf = canvas.Canvas(stream)
    # PDF content order is left column, then right; layout mode interleaves equal-height lines.
    for x, label in [(40, "LEFT"), (320, "RIGHT")]:
        for i in range(30):
            pdf.drawString(x, 780 - i * 20, f"{label}-{i} evidence and experiment conditions.")
    pdf.save()

    def fetch(url):
        if "/html/" in url:
            raise ImportFailure("HTML unavailable")
        return stream.getvalue(), "application/pdf", url

    _, _, url, parsed = resolve_paper(URL, (ABS, "text/html", URL), fetch)
    text = parsed["blocks"][0]["text"]
    assert text.index("LEFT-29") < text.index("RIGHT-0")
    assert parsed["parser_version"] == PDF_PARSER_VERSION
    version = SimpleNamespace(id="doc", final_url=url, **parsed)
    data = GenerationInput(
        document_version_id="doc",
        category="timeseries",
        publisher="arXiv",
        nature="preprint",
        request_key="pdf-reading-order",
    )
    assert source_snapshot(version, data)["coverage"] == "fulltext"
    version.parser_version = PARSER_VERSION
    assert source_snapshot(version, data)["coverage"] == "fulltext"


FORMULA_SOURCE = (
    'The model is 2.3 \\times faster with x_{i}\\in\\mathbb{R}^{d} and "stable" output at 95 \\% load. '
    "The error is -0.35 on set A and \\hat{y} is the estimate. Sizes n\\in\\{500,1000\\} ."
)


@pytest.mark.parametrize(
    "quote, expected",
    [
        ("2.3× faster with x_i∈R^d", "2.3 \\times faster with x_{i}\\in\\mathbb{R}^{d}"),
        ("“stable” output at 95% load", '"stable" output at 95 \\% load'),
        ("Sizes n∈{500,1000}", "Sizes n\\in\\{500,1000\\}"),
        ("Sizes n∈{500,100}", None),
        ("The error is −0.35 on set A", "The error is -0.35 on set A"),
        # 数字、正负号、文字、大小写和变量不同，或从数字中间截断，都不能对应。
        ("2.4× faster with x_i∈R^d", None),
        ("faster with x_j∈R^d", None),
        ("“stable” output at 9% load", None),
        ("“stable” output at 95% loads", None),
        ("“Stable” output at 95% load", None),
        ("The error is 0.35 on set “A”", None),
        ("model is 2.3× slower", None),
        ("5% load", None),
        ("\u200b0.35 on set A", None),
        ("set A and y is the estimate", None),
    ],
)
def test_evidence_alignment_ignores_only_symbol_notation(quote, expected):
    from app.generation import GeneratedEvidence, align_evidence

    blocks = {"block-1": {"kind": "paragraph", "text": FORMULA_SOURCE}}
    evidence = GeneratedEvidence(key="e1", block_id="block-1", quote=quote, claim="原文事实", conditions="")
    align_evidence(evidence, blocks)
    assert evidence.quote == (expected or quote)
    assert (evidence.quote in FORMULA_SOURCE) is bool(expected) or quote in FORMULA_SOURCE
