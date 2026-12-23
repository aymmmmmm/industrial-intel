import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
from datetime import date, datetime
from io import BytesIO
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from pypdf import PdfReader

from .config import settings


PARSER_VERSION = "v7"
# 这些站点的正文不在页面的 main 或首个 article 中，按已核对的结构提取：域名 -> (路径前缀, 正文选择器)。
BODY_SELECTORS = {
    "press.siemens.com": (
        "/global/en/pressrelease/",
        "article.c2-ct-press-release section.Intro, "
        "article.c2-ct-press-release section.Row:not(.VisibleCols2)",
    ),
    "www.trendminer.com": ("/resources/", "main .text-rich-text.w-richtext"),
    "www.uptimeai.com": ("/resources/", "div.resource-article__body"),
    "www.luculent.net": ("/pc/newsdetail", "div.pain_content"),
    "www.hollysys.com": ("/about-us/news/", "div.page_cont_le_top"),
    "im-mining.com": ("/20", "div.post-content"),
}
# TrendMiner 资料页的结构化日期是网站系统的写入时间，以页面显示的发布日期为准。
TRENDMINER_RESOURCE_DATE = ".blog-post-header1_date-wrapper .text-weight-semibold"
# 已核对的正文页日期位置，均为发布日期而不是更新日期。
DATE_SELECTORS = {
    "www.taosdata.com": "p.gb-text-e3756217",
    "www.supcon.com": "div.time.font16.marginT10",
    "www.timecho.com": "header time",
    "www.cosmoplat.com": "div.article-meta span.article-date",
    "www.luculent.net": "div.pain_spot div.sub_text span:nth-of-type(2)",
    "www.hollysys.com": "div.nllw_ri_time p",
}


class ImportFailure(ValueError):
    pass


class TransientImportFailure(ImportFailure):
    """The same request may succeed later, such as after a DNS or connection failure."""


def canonical_url(url: str) -> str:
    try:
        parsed = urlsplit(url.strip())
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError()
        if parsed.port not in {None, 80, 443}:
            raise ValueError()
        host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if ":" in host:
            host = f"[{host}]"
        default_port = 443 if parsed.scheme == "https" else 80
        netloc = host if parsed.port in {None, default_port} else f"{host}:{parsed.port}"
        query = urlencode(
            [
                (k, v)
                for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}
            ]
        )
        return urlunsplit((parsed.scheme, netloc, parsed.path or "/", query, ""))
    except (ValueError, UnicodeError):
        raise ImportFailure("只支持不含账号密码、使用标准端口的 HTTP 或 HTTPS 链接") from None


def doh_addresses(host: str) -> list[str]:
    """Optional fixed resolver for hosts using fake-IP DNS; target addresses remain checked."""
    connection = http.client.HTTPSConnection(
        "cloudflare-dns.com", timeout=10, context=ssl.create_default_context()
    )
    try:
        query = urlencode({"name": host, "type": "A"})
        connection.request("GET", f"/dns-query?{query}", headers={"Accept": "application/dns-json"})
        response = connection.getresponse()
        if response.status != 200:
            raise TransientImportFailure("公共 DNS 服务不可用")
        raw = response.read(32769)
        if len(raw) > 32768:
            raise ImportFailure("公共 DNS 响应超过限制")
        payload = json.loads(raw)
        if payload.get("Status") == 3:
            raise ImportFailure("公共 DNS 未找到来源地址")
        if payload.get("Status") != 0:
            raise TransientImportFailure("公共 DNS 查询失败")
        return [answer["data"] for answer in payload.get("Answer", []) if answer.get("type") == 1]
    except ImportFailure:
        raise
    except (OSError, http.client.HTTPException, ValueError, KeyError):
        raise TransientImportFailure("公共 DNS 查询失败") from None
    finally:
        connection.close()


def public_address(host: str, port: int) -> str:
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    try:
        addresses = (
            [str(literal)]
            if literal
            else (
                doh_addresses(host)
                if settings.dns_mode == "cloudflare"
                else list(
                    dict.fromkeys(
                        item[4][0] for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                    )
                )
            )
        )
    except OSError:
        raise TransientImportFailure("来源域名无法解析") from None
    if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        raise ImportFailure("不能导入本机、内网或保留地址")
    return addresses[0]


def download(
    url: str, *, allow_feed: bool = False, allow_json: bool = False,
    accepted_media: frozenset[str] | None = None, origin: str | None = None,
    max_bytes: int | None = None, timeout: float = 20,
) -> tuple[bytes, str, str]:
    """Pin each validated address to the socket; redirects are validated independently."""
    current = canonical_url(url)
    for _ in range(6):
        parts = urlsplit(current)
        if origin and (parts.scheme, parts.netloc) != ("https", origin):
            raise ImportFailure("资源离开原文所在的 HTTPS 站点")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        address = public_address(parts.hostname, port)
        if parts.scheme == "https":
            conn = http.client.HTTPSConnection(
                parts.hostname, port, timeout=timeout, context=ssl.create_default_context()
            )
        else:
            conn = http.client.HTTPConnection(parts.hostname, port, timeout=timeout)
        # The hostname remains available for TLS SNI and certificate verification.
        conn._create_connection = lambda target, timeout, source_address=None: socket.create_connection(
            (address, port), timeout, source_address
        )
        try:
            path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
            conn.request(
                "GET",
                path,
                headers={
                    "User-Agent": "IndustrialIntel/0.1 (public-source reader)",
                    "Accept-Encoding": "identity",
                },
            )
            response = conn.getresponse()
            if response.status in {301, 302, 303, 307, 308}:
                location = response.getheader("Location")
                if not location:
                    raise ImportFailure("来源重定向缺少目标地址")
                current = canonical_url(urljoin(current, location))
                continue
            if response.status != 200:
                failure = (
                    TransientImportFailure
                    if response.status == 429 or response.status >= 500
                    else ImportFailure
                )
                raise failure(f"来源返回 HTTP {response.status}")
            media = response.getheader("Content-Type", "").split(";")[0].strip().lower()
            allowed = {"text/html", "application/xhtml+xml", "application/pdf"}
            if allow_feed:
                allowed |= {"application/atom+xml", "application/rss+xml", "application/xml", "text/xml"}
            if allow_json:
                allowed.add("application/json")
            if accepted_media is not None:
                allowed = accepted_media
            if media not in allowed:
                raise ImportFailure(f"暂不支持此内容类型：{media or '未知'}")
            size_limit = min(max_bytes, settings.import_max_bytes) if max_bytes else settings.import_max_bytes
            raw = response.read(size_limit + 1)
            if len(raw) > size_limit:
                raise ImportFailure("原文超过单次导入大小限制")
            return raw, media, current
        except (OSError, http.client.HTTPException):
            raise TransientImportFailure("读取来源失败，可能是连接超时、网络或证书问题") from None
        finally:
            conn.close()
    raise ImportFailure("来源重定向次数过多")


def parse_document(raw: bytes, media: str, *, pdf_reading_order=False, final_url="") -> dict:
    warnings = []
    published = None
    blocks = []
    if media == "application/pdf":
        reader = PdfReader(BytesIO(raw))
        if reader.is_encrypted:
            raise ImportFailure("PDF 已加密，无法读取正文")
        if len(reader.pages) > settings.import_max_pages:
            raise ImportFailure("PDF 页数超过单次解析限制")
        title = str((reader.metadata or {}).get("/Title") or "未命名 PDF")[:1000]
        for index, page in enumerate(reader.pages):
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > 10_000_000:
                raise ImportFailure(f"PDF 第 {index + 1} 页内容过大，需人工处理")
            mode = "plain" if pdf_reading_order else "layout"
            text = (page.extract_text(extraction_mode=mode) or "").strip()
            if text:
                blocks.append(
                    {
                        "id": f"page-{index + 1}",
                        "kind": "paragraph",
                        "text": text,
                        "locator": f"第 {index + 1} 页",
                        "page": index + 1,
                    }
                )
        if blocks:
            # Only the explicit publication label is accepted, never the PDF creation date.
            match = re.search(r"\bPublished:\s*(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", blocks[0]["text"])
            months = {
                name: index
                for index, name in enumerate(
                    (
                        "January",
                        "February",
                        "March",
                        "April",
                        "May",
                        "June",
                        "July",
                        "August",
                        "September",
                        "October",
                        "November",
                        "December",
                    ),
                    1,
                )
            }
            if match and match[2] in months:
                try:
                    published = date(int(match[3]), months[match[2]], int(match[1]))
                except ValueError:
                    pass
        warnings.append("PDF 仅提取可识别文字并保留页码；表格列关系、图表与扫描内容需要人工核对。")
    else:
        soup = BeautifulSoup(raw, "html.parser")
        title_node = soup.find("meta", attrs={"property": "og:title"})
        title = (title_node.get("content") if title_node else None) or (
            soup.title.get_text(" ", strip=True) if soup.title else "未命名网页"
        )
        arxiv_abstract = soup.select_one("meta[name='citation_arxiv_id']") is not None
        if arxiv_abstract:
            citation_title = soup.select_one("meta[name='citation_title']")
            if citation_title:
                title = citation_title.get("content") or title
            warnings.append("仅提取 arXiv 预印本摘要；未读取论文全文，不补写实验细节或同行评审结论。")
        # Read only an article's explicit publication date, not dateModified or website metadata.
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                payload = json.loads(script.string or script.get_text())
            except (ValueError, TypeError):
                continue
            nodes = payload if isinstance(payload, list) else [payload]
            nodes = [
                child
                for node in nodes
                if isinstance(node, dict)
                for child in (node.get("@graph", [node]))
                if isinstance(child, dict)
            ]
            for node in nodes:
                types = node.get("@type", [])
                types = [types] if isinstance(types, str) else types
                if not isinstance(types, list) or any(not isinstance(t, str) for t in types):
                    continue
                if not set(types or []) & {"Article", "NewsArticle", "BlogPosting", "ScholarlyArticle"}:
                    continue
                try:
                    published = date.fromisoformat(str(node.get("datePublished", ""))[:10])
                except ValueError:
                    continue
                break
            if published:
                break
        for selector, attr in [
            ("meta[property='article:published_time']", "content"),
            ("meta[name='citation_publication_date']", "content"),
            ("meta[name='citation_date']", "content"),
            ("meta[name='dc:date.created']", "content"),
            ("time[datetime]", "datetime"),
        ]:
            if selector == "meta[name='dc:date.created']" and not soup.select_one(
                "article.c2-ct-press-release"
            ):
                continue
            # 导航、侧栏和相关文章链接里的时间不属于当前文章。
            node = next(
                (n for n in soup.select(selector) if not n.find_parent(["nav", "aside", "footer", "a"])), None
            )
            if node:
                try:
                    published = date.fromisoformat(node.get(attr, "")[:10].replace("/", "-"))
                    break
                except ValueError:
                    pass
        if published is None:
            # These verified article headers contain publication dates, not update timestamps.
            host = urlsplit(final_url).hostname
            selector = DATE_SELECTORS.get(host)
            nodes = soup.select(selector) if selector else []
            if len(nodes) == 1:
                match = re.match(
                    r"^(20\d{2})[-.年](\d{1,2})[-.月](\d{1,2})(?:日|\s|$)", nodes[0].get_text(" ", strip=True)
                )
                if match:
                    try:
                        published = date(*map(int, match.groups()))
                    except ValueError:
                        pass
        location = urlsplit(final_url)
        if location.hostname == "www.trendminer.com" and location.path.startswith("/news/"):
            # The publisher nests the release body inside a header alongside navigation.
            release = soup.select_one(".news-item_press-release-body_content .w-richtext")
            if release is None:
                raise ImportFailure("TrendMiner 公告缺少正文，需检查页面结构")
            soup = release.extract()
        if location.hostname == "www.trendminer.com" and location.path.startswith("/resources/"):
            published = None
            for node in soup.select(TRENDMINER_RESOURCE_DATE):
                try:
                    published = datetime.strptime(node.get_text(" ", strip=True), "%B %d, %Y").date()
                    break
                except ValueError:
                    continue
        prefix, selector = BODY_SELECTORS.get(location.hostname, (None, None))
        if prefix and location.path.startswith(prefix):
            sections = soup.select(selector)
            if not sections:
                raise ImportFailure("页面缺少正文区域，需检查页面结构")
            # 有的页面把正文放在 header 中，须在清理页面框架之前取出。
            soup = soup.new_tag("div")
            for section in sections:
                soup.append(section.extract())
        for node in soup.select("script,style,nav,header,footer,aside,noscript,form"):
            node.decompose()
        main = soup.find("main")
        # Related-article cards outside main must not replace the page's actual body.
        root = (main.find("article") or main) if main else (soup.find("article") or soup.body or soup)
        tags = ["h1", "h2", "h3", "p", "li", "table", "div"]
        if arxiv_abstract:
            root = soup.select_one("blockquote.abstract")
            if root is None:
                raise ImportFailure("arXiv 页面缺少摘要正文，需检查页面结构")
        for node in [root] if arxiv_abstract else root.find_all(tags):
            # Some publishers put whole paragraphs in leaf divs instead of p elements.
            # Containers with block descendants are traversed, not copied a second time.
            if node.name == "div" and (
                node.find(tags) or node.find_parent(["p", "li"]) or len(node.get_text(" ", strip=True)) < 40
            ):
                continue
            if node.find_parent("table") or (node.name == "p" and node.find_parent("li")):
                continue
            text = node.get_text(" ", strip=True)
            if not text:
                continue
            block = {
                "id": f"block-{len(blocks) + 1}",
                "kind": "paragraph",
                "text": text,
                "locator": f"正文第 {len(blocks) + 1} 块",
            }
            if node.name == "table":
                rows = [
                    [cell.get_text(" ", strip=True) for cell in row.find_all(["th", "td"])]
                    for row in node.find_all("tr")
                ]
                block.update(kind="table", rows=[row for row in rows if row])
                if node.select("[rowspan], [colspan]"):
                    warnings.append(f"{block['locator']} 含合并单元格，引用前需核对原表。")
            blocks.append(block)
    if not blocks or sum(len(b["text"]) for b in blocks) < 30:
        raise ImportFailure("未提取到足够正文；页面可能需要登录、动态加载，或 PDF 为扫描件")
    if published is None:
        warnings.append("未可靠识别原始发布日期，日期保持未知。")
    return {
        "parser_version": PARSER_VERSION,
        "title": title[:1000],
        "published_date": published,
        "blocks": blocks,
        "warnings": warnings,
        "content_hash": hashlib.sha256(raw).hexdigest(),
    }
