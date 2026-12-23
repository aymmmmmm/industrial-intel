"""Resolve arXiv papers to archived full text while retaining publication metadata."""

import re
from urllib.parse import urlsplit, urljoin
from datetime import date

from bs4 import BeautifulSoup

from .extraction import ImportFailure, TransientImportFailure, parse_document

ARXIV_ID = re.compile(
    r"^/(?:abs|html|pdf)/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?)(?:\.pdf)?/?$"
)
PARSER_VERSION = "arxiv-fulltext-v1"
PDF_PARSER_VERSION = "arxiv-fulltext-pdf-v2"


def arxiv_id(url):
    parts = urlsplit(url)
    if parts.hostname not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        return None
    match = ARXIV_ID.fullmatch(parts.path)
    return match[1] if match else None


def paper_identity(url):
    identity = arxiv_id(url)
    if identity:
        return "https://arxiv.org/abs/" + re.sub(r"v\d+$", "", identity)
    parts = urlsplit(url)
    if parts.hostname == "papers.phmsociety.org":
        match = re.match(r"(/index.php/[^/]+/article)/(?:view|download)/(\d+)", parts.path)
        if match:
            return "https://papers.phmsociety.org" + match[1] + "/view/" + match[2]
    return url


def parse_full_html(raw):
    soup = BeautifulSoup(raw, "html.parser")
    root = soup.select_one("article.ltx_document")
    if root is None or len(root.select("section")) < 2:
        raise ImportFailure("arXiv 未返回可识别的全文 HTML")
    for math in root.select("math"):
        math.replace_with(math.get("alttext") or math.get_text(" ", strip=True))
    for node in root.select("script,style,nav,form,.ltx_bibliography"):
        node.decompose()
    blocks, selected, warnings = [], set(), []
    selector = "h1,h2,h3,h4,h5,h6,p,li,table,figcaption,div.ltx_para,div.ltx_equation,div.ltx_equationgroup,div.ltx_abstract"
    for node in root.select(selector):
        if any(id(parent) in selected for parent in node.parents):
            continue
        text = node.get_text(" ", strip=True)
        if not text:
            continue
        selected.add(id(node))
        section = node.find_parent("section")
        heading = section.find(re.compile(r"^h[1-6]$")) if section else None
        locator = heading.get_text(" ", strip=True) if heading else "论文正文"
        anchor = node.get("id")
        if anchor:
            locator += " · " + anchor
        block = {"id": f"block-{len(blocks) + 1}", "kind": "paragraph", "text": text, "locator": locator}
        if node.name == "table":
            block["kind"] = "table"
            # Keep table text once. Preserve row boundaries without duplicating all cells in the model input.
            block["text"] = "\n".join(
                " | ".join(
                    cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"], recursive=False)
                )
                for row in node.find_all("tr")
            )
            if node.select("[rowspan], [colspan]"):
                warnings.append("全文表格包含合并单元格，引用数值前需核对原表的行列对应。")
        blocks.append(block)
    if sum(len(b["text"]) for b in blocks) < 1000:
        raise ImportFailure("arXiv HTML 正文过短，不能确认为论文全文")
    import hashlib

    return {
        "parser_version": PARSER_VERSION,
        "title": root.h1.get_text(" ", strip=True) if root.h1 else "arXiv 论文",
        "published_date": None,
        "blocks": blocks,
        "warnings": list(dict.fromkeys(warnings))
        + [
            "已获取 arXiv HTML 全文及可解析附录；参考文献目录不作为正文。图片仅保留图注，图中数值需核对原图。预印本不代表已经同行评审。"
        ],
        "content_hash": hashlib.sha256(raw).hexdigest(),
    }


def resolve_paper(url, initial, fetch):
    """Use the same SSRF-protected downloader for metadata, HTML, and PDF."""
    identity = arxiv_id(url)
    if not identity:
        return resolve_journal(url, initial, fetch)
    raw, media, final_url = initial
    if arxiv_id(final_url) != identity:
        # An unversioned arXiv URL may redirect to its latest numbered version.
        if paper_identity(final_url) != paper_identity(url) or re.search(r"v\d+$", identity):
            raise ImportFailure("论文链接跳转到了其他原文，未生成解读")
    metadata = None
    if "/abs/" in urlsplit(final_url).path:
        metadata = parse_document(raw, media)
        soup = BeautifulSoup(raw, "html.parser")
        pdf_link = soup.select_one("meta[name='citation_pdf_url']")
        if pdf_link:
            linked_id = arxiv_id(pdf_link.get("content", ""))
            if linked_id and paper_identity("https://arxiv.org/abs/" + linked_id) == paper_identity(url):
                if not re.search(r"v\d+$", identity):
                    identity = linked_id
    else:
        meta_raw, meta_media, meta_url = fetch("https://arxiv.org/abs/" + identity)
        if paper_identity(meta_url) != paper_identity(url):
            raise ImportFailure("论文元数据与全文不对应")
        metadata = parse_document(meta_raw, meta_media)
    candidates = ["https://arxiv.org/html/" + identity, "https://arxiv.org/pdf/" + identity]
    failures, transient = [], False
    for candidate in candidates:
        try:
            if candidate == final_url:
                body, kind, resolved = raw, media, final_url
            else:
                body, kind, resolved = fetch(candidate)
            resolved_id = arxiv_id(resolved)
            if not resolved_id or paper_identity(resolved) != paper_identity(url):
                raise ImportFailure("全文地址与论文编号不对应")
            if re.search(r"v\d+$", identity) and resolved_id != identity:
                raise ImportFailure("全文版本与请求版本不对应")
            if "/html/" in urlsplit(candidate).path:
                parsed = parse_full_html(body)
            else:
                if kind != "application/pdf":
                    raise ImportFailure("全文 PDF 返回了其他格式")
                parsed = parse_document(body, kind, pdf_reading_order=True)
                parsed["parser_version"] = PDF_PARSER_VERSION
                if sum(len(b["text"]) for b in parsed["blocks"]) < 1000:
                    raise ImportFailure("PDF 可识别正文不足，需人工核对")
                parsed["warnings"].append("已获取 arXiv PDF 全文；预印本不代表已经同行评审。")
            parsed["title"] = metadata["title"]
            parsed["published_date"] = metadata["published_date"]
            if parsed["published_date"]:
                parsed["warnings"] = [w for w in parsed["warnings"] if "日期保持未知" not in w]
            return body, kind, resolved, parsed
        except (ImportFailure, OSError) as exc:
            failures.append(str(exc))
            transient = transient or isinstance(exc, TransientImportFailure)
    failure = TransientImportFailure if transient else ImportFailure
    raise failure("论文全文获取失败，未降级为摘要生成：" + "；".join(failures))


def resolve_journal(url, initial, fetch):
    """Read public PHM Society PDFs through the publisher's citation metadata."""
    if urlsplit(url).hostname != "papers.phmsociety.org" or "/article/" not in urlsplit(url).path:
        return (*initial, None)
    canonical = paper_identity(url)
    raw, media, final_url = initial
    if media == "application/pdf":
        metadata_raw, _, metadata_url = fetch(canonical)
    else:
        metadata_raw, metadata_url = raw, final_url
    if paper_identity(metadata_url) != canonical:
        raise ImportFailure("期刊元数据与请求论文不对应")
    soup = BeautifulSoup(metadata_raw, "html.parser")

    def meta(name):
        node = soup.select_one('meta[name="' + name + '"]')
        return node.get("content", "").strip() if node else ""

    pdf = urljoin(metadata_url, meta("citation_pdf_url"))
    if not meta("citation_pdf_url") or paper_identity(pdf) != canonical:
        raise ImportFailure("期刊未提供对应的公开全文 PDF，未降级为摘要生成")
    body, kind, resolved = (
        (raw, media, final_url)
        if media == "application/pdf" and paper_identity(final_url) == canonical
        else fetch(pdf)
    )
    if kind != "application/pdf" or paper_identity(resolved) != canonical:
        raise ImportFailure("期刊全文 PDF 与请求论文不对应")
    parsed = parse_document(body, kind, pdf_reading_order=True)
    if sum(len(b["text"]) for b in parsed["blocks"]) < 1000:
        raise ImportFailure("期刊全文可识别正文不足，请人工核对")
    parsed["parser_version"] = "phm-fulltext-v2"
    parsed["title"] = meta("citation_title") or parsed["title"]
    try:
        parsed["published_date"] = date.fromisoformat(meta("citation_date").replace("/", "-"))
    except ValueError:
        parsed["published_date"] = None
    if parsed["published_date"]:
        parsed["warnings"] = [w for w in parsed["warnings"] if "日期保持未知" not in w]
    parsed["warnings"].append("已获取 PHM Society 公开 PDF 全文；表格列对应及图中数值仍需核对原 PDF。")
    return body, kind, resolved, parsed
