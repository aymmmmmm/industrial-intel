"""Collect attributed figures from an archived article, independently of publication."""

import base64
import binascii
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import PROJECT_ROOT, settings
from .extraction import ImportFailure, canonical_url, download
from .supplemental_figures import linked_manual_figures
from .figure_candidates import captioned_zoom, decorative_element, original_asset_url, raster_candidates

FIGURE_REVISION = 10
SEEQ_SCREENSHOT = re.compile(
    r"https://cdn-ilfamnp\.nitrocdn\.com/dYNyLkptyHOwReENgaawZGlaOYdhwjFJ/assets/images/optimized/"
    r"rev-[0-9a-f]+/www\.seeq\.com/wp-content/uploads/(Screenshot[-\w.]+\.(?:png|jpe?g|webp))"
)
VECTOR_SOURCE = 'object[type="image/svg+xml"][data]'
MAX_IMAGES = 2
MAX_BYTES = 1_500_000
RASTER_MEDIA = frozenset({"image/png", "image/jpeg", "image/webp"})
HTML_MEDIA = frozenset({"text/html", "application/xhtml+xml"})
KEY = re.compile(r"[a-f0-9]{64}\.(?:png|jpg)")
ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
FIGURE = re.compile(r"^(?:Figure|Fig\.)\s*\d+[a-z]?[.:]\s*\S", re.I)
DECORATIVE = re.compile(
    r"logo|avatar|portrait|headshot|author[-_ ]photo|thumbnail|banner|tracking|pixel|sponsor|award|qr[-_ ]?code|微信扫码|二维码|头像|海报|页眉|封面",
    re.I,
)
TECHNICAL = re.compile(
    r"架构|界面|曲线|算法|流程|诊断|仪表板|数据流|实验|预测|对比|architecture|workflow|dashboard|screenshot|comparison|framework|performance|pipeline|diagram",
    re.I,
)
THIRD_PARTY = re.compile(
    r"courtesy|reproduc|reprint|adapted|modified from|taken from|obtained from|after\s+\w+\s+et al|used with|permission|copyright|©|source\s*[:：]|credit\s*[:：]|\[\d+(?:[,–-]\d+)*\]|来源[：:]|转载|授权使用",
    re.I,
)


def _clean(value):
    return " ".join(str(value or "").split())


def _root():
    return settings.data_dir / "article-images"


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        try:
            output.write(data)
            output.close()
            os.replace(output.name, path)
        finally:
            Path(output.name).unlink(missing_ok=True)


def read_document_images(version_id):
    missing = {"status": "missing", "images": [], "links": []}
    if not ID.fullmatch(version_id):
        return missing
    try:
        snapshot = json.loads((_root() / "documents" / (version_id + ".json")).read_text())
        if (isinstance(snapshot, dict) and isinstance(snapshot.get("images"), list)
                and isinstance(snapshot.get("links"), list) and "status" in snapshot):
            return snapshot
        return missing
    except (FileNotFoundError, ValueError):
        return missing


def cached_image_path(version_id, key):
    if not KEY.fullmatch(key):
        return None
    if any(row["key"] == key for row in read_document_images(version_id)["images"]):
        path = _root() / "files" / key
        if path.is_file():
            return path
    return None


def _store(raw):
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            w, h = image.size
            if w < 220 or h < 100 or max(w / h, h / w) > 7 or w * h > 20_000_000 or getattr(image, "is_animated", False):
                return None
            image.thumbnail((2000, 2000))
            image = ImageOps.exif_transpose(image)
            canvas = Image.new("RGB", image.size, "white")
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                canvas.paste(rgba, mask=rgba.getchannel("A"))
            else:
                canvas.paste(image.convert("RGB"))
            output = io.BytesIO()
            canvas.save(output, "PNG")
            ext = "png"
            if output.tell() > MAX_BYTES:
                output = io.BytesIO()
                canvas.save(output, "JPEG", quality=82)
                ext = "jpg"
            data = output.getvalue()
            if len(data) > MAX_BYTES:
                return None
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None
    key = hashlib.sha256(data).hexdigest() + "." + ext
    path = _root() / "files" / key
    if not path.is_file():
        _atomic(path, data)
    return key


def _license_url(href):
    parts = urlsplit(href)
    if parts.scheme not in {"http", "https"} or parts.netloc.lower() not in {
        "creativecommons.org",
        "www.creativecommons.org",
    }:
        return ""
    path = parts.path.rstrip("/")
    if re.fullmatch(r"/licenses/by/(?:[234]\.0(?:/us)?|2\.5)|/publicdomain/zero/1\.0", path):
        return "https://creativecommons.org" + path + "/"
    return ""


def _credits(soup):
    tags = soup.select('meta[name="citation_author"], meta[name="author"], [class~="ltx_personname"]')
    return "; ".join(dict.fromkeys(_clean(t.get("content") or t.get_text(" ", strip=True)) for t in tags))


@lru_cache(maxsize=1)
def _selection():
    path = PROJECT_ROOT / "skills" / "article-figures" / "selection.json"
    terms = json.loads(path.read_text())
    return tuple(t.casefold() for t in terms["prefer"]), tuple(t.casefold() for t in terms["exclude"])


def _rank(caption, title):
    prefer, exclude = _selection()
    label = caption.casefold()
    if any(term in label for term in exclude) or DECORATIVE.search(caption):
        return -1
    title = title.casefold()
    overlap = {
        word
        for word in re.findall(r"[a-z][a-z0-9-]{3,}", title)
        if word not in {"with", "from", "using", "this", "that", "based", "analysis", "study"}
        and word in label
    }
    technical = [term for term in prefer if term in label]
    return (
        int(bool(FIGURE.match(caption)))
        + 2 * min(4, len(overlap))
        + sum(1 + int(term in title) for term in technical)
    )


def _caption_text(tag):
    for node in tag.select("annotation, annotation-xml, script, style, [hidden]"):
        node.decompose()
    for math in tag.select("math"):
        value = math.get_text("", strip=True)
        if value:
            math.replace_with(value)
    return re.sub(r"\s+([,:;.)])", r"\1", _clean(tag.get_text(" ", strip=True)))


def _wordpress_screenshot_context(fig, src):
    if not fig or "wp-block-image" not in (fig.get("class") or []):
        return ""
    body = fig.find_parent(class_=["post-body", "entry-content", "wp-block-post-content"])
    filename = src.split("?", 1)[0].split("#", 1)[0].rsplit("/", 1)[-1]
    if not body or not re.fullmatch(r"screen[-_ ]?shot(?:[-_. ].*)?\.(?:png|jpe?g|webp)", filename, re.I):
        return ""
    previous = fig.find_previous_sibling()
    if not previous or previous.name != "p":
        return ""
    context = _clean(previous.get_text(" ", strip=True))
    if not re.search(r"\b(?:workbench|dashboard|interface|toolbar|menu|chart|workflow)\b|工作台|界面|图表", context, re.I):
        return ""
    opening = re.split(r"(?<=[.!?。！？])\s*|[；;]", context, maxsplit=1)[0]
    if not opening:
        return ""
    excerpt = opening if len(opening) <= 100 else opening[:99].rstrip() + "…"
    return f"原文截图，位于“{excerpt}”段落之后"


@lru_cache(maxsize=1)
def _reviewed_originals():
    path = PROJECT_ROOT / "skills" / "article-figures" / "reviewed-originals.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _reviewed_original(soup, url):
    review = _reviewed_originals().get(url)
    if not review or not soup.select_one('head link[rel~="canonical"][href]'):
        return []
    if not _canonical_article_matches(soup, url):
        return []
    approved = review["asset"]
    if not any(tag.get("content") == approved for tag in soup.select('head meta[property="og:image"]')):
        return []
    for img in soup.select(review["selector"]):
        if (decorative_element(img) or img.find_parent(["nav", "footer", "aside", "template", "noscript", "a"])
                or img.find_parent(attrs={"hidden": True}) or img.find_parent(attrs={"aria-hidden": "true"})):
            continue
        matches = [asset for asset in raster_candidates(img, url) if original_asset_url(asset) == approved]
        if matches:
            return [{
                "caption": review["caption"], "source_url": url, "asset": approved,
                "asset_candidates": list(dict.fromkeys([*matches, approved])),
                "figure_license": None, "ambiguous": False, "vector": False, "wp_image": None,
                "context_only": True, "dimensions": review["dimensions"], "reviewed_sha256": review["sha256"],
                "reviewed_rgba_sha256": review["rgba_sha256"],
            }]
    return []


def _lead_for_review(soup, url):
    if not soup.select_one('head link[rel~="canonical"][href]') or not _canonical_article_matches(soup, url):
        return None
    social = {original_asset_url(tag["content"]) for tag in soup.select('head meta[property="og:image"][content]')}
    for img in soup.select(".post-featured-image img.wp-post-image, [data-framer-name='Founder Story'] img"):
        if (decorative_element(img) or img.find_parent(["aside", "footer", "nav", "template", "noscript", "a"])
                or img.find_parent(attrs={"hidden": True}) or img.find_parent(attrs={"aria-hidden": "true"})):
            continue
        for asset in raster_candidates(img, url):
            if original_asset_url(asset) in social and not DECORATIVE.search(asset + " " + _clean(img.get("alt"))):
                return {"asset": asset, "source_url": url, "reason": "原文有题图，画面与正文的关系待核对"}


def _html_figures(soup, url):
    reviewed = _reviewed_original(soup, url)
    scope = (soup.select_one("article") or soup.select_one("main") or soup.select_one('[role="main"]')
             or soup.select_one('[itemprop="articleBody"], .entry-content, .post-body, .wp-block-post-content'))
    if not scope:
        return reviewed
    rows = []
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    elements = [
        tag for tag in scope.select('img, figure[id] object[type="image/svg+xml"][data]')
        if not tag.find_parent(["aside", "header", "footer", "nav", "noscript", "template"])
        and not decorative_element(tag)
        and not tag.find_parent(attrs={"hidden": True}) and not tag.find_parent(attrs={"aria-hidden": "true"})
    ]
    raster, zoom_captions = {}, {}
    for tag in elements:
        if tag.name == "img":
            candidates = raster_candidates(tag, url)
            if zoom := captioned_zoom(tag, url):
                asset, zoom_captions[id(tag)] = zoom
                if asset not in candidates:
                    candidates.append(asset)
            raster[id(tag)] = candidates
    for img in elements:
        fig = img.find_parent("figure")
        raster_count = sum(bool(raster.get(id(tag))) for tag in fig.select("img")) if fig else 0
        adjacent = img.find_next_sibling()
        caption = fig.find("figcaption") if fig else (adjacent if adjacent and adjacent.name == "figcaption" else None)
        caption = caption or zoom_captions.get(id(img))
        label = _caption_text(caption) if caption else _clean(img.get("alt"))
        if img.name == "object":
            # An external object must identify a numbered figure. Its source is handled separately.
            if not fig or not fig.get("id") or not caption or not FIGURE.match(label) or raster_count:
                continue
            try:
                candidates = [canonical_url(urljoin(url, img["data"]))]
            except (ImportFailure, ValueError):
                continue
        else:
            candidates = raster[id(img)]
            if not candidates and fig and fig.select_one(VECTOR_SOURCE):
                continue
        src = candidates[0] if candidates else ""
        if DECORATIVE.search(label + " " + src) or img.get("role") == "presentation":
            continue
        # Some CMS publish visible captions as a sibling paragraph in the image wrapper.
        sibling = img.find_next_sibling(["p", "span", "small"])
        visible_caption = bool(label and sibling and _clean(sibling.get_text(" ", strip=True)) == label)
        anchor = (fig or img).get("id")
        placeholder = not label or bool(
            re.fullmatch(
                r"(?:image|figure|img|photo|图片)(?:[ _.-]?\d+)?(?:\.(?:png|jpe?g|webp))?", label, re.I
            )
        )
        context_label = _wordpress_screenshot_context(fig, src) if placeholder and not caption else ""
        if context_label:
            label = context_label
        elif not caption and not visible_caption and placeholder:
            heading = img.find_previous(["h2", "h3", "h4"])
            if not (heading and scope in heading.parents and img.find_parent(["p", "figure"]) and src):
                continue
            section = _clean(heading.get_text(" ", strip=True))
            if not section or section.casefold() in {
                "contents",
                "related articles",
                "目录",
                "相关文章",
                "参考文献",
            }:
                continue
            label = f"原文《{section}》一节配图"
            anchor = anchor or heading.get("id")
        elif not (caption or visible_caption or TECHNICAL.search(label)):
            continue
        if not src and not (anchor and caption and FIGURE.match(label)):
            continue
        score = _rank(label, title)
        if score < 0 or len(label) < 6:
            continue
        source_url = url + ("#" + quote(anchor, safe="") if anchor else "")
        scoped = fig.select_one('[rel~="license"][href]') if fig else None
        if any(row["asset"] == src and (src or row["source_url"] == source_url) for row in rows):
            continue
        rows.append(
            {
                "score": score,
                "caption": label,
                "source_url": source_url,
                "asset": src,
                "asset_candidates": candidates,
                "figure_license": scoped.get("href") if scoped else None,
                "ambiguous": bool(fig and raster_count + len(fig.select(VECTOR_SOURCE)) > 1),
                "vector": img.name == "object",
                "context_only": bool(context_label),
                "wp_image": next((name for name in img.get("class", []) if re.fullmatch(r"wp-image-\d+", name)), None),
                "figure_caption": bool(fig and caption),
                "dimensions": (str(img.get("width", "")), str(img.get("height", ""))),
            }
        )
    assets = {row["asset"] for row in reviewed}
    remaining = [row for row in rows if row["asset"] not in assets]
    return (sorted(remaining, key=lambda row: row["score"], reverse=True) + reviewed)[:8]


def _arxiv_abstract(url, soup):
    parts = urlsplit(url)
    article = re.fullmatch(r"/html/(\d{4}\.\d{4,5})(v\d+)?/?", parts.path)
    if parts.netloc != "arxiv.org" or parts.scheme != "https" or not article:
        return None
    for a in soup.select('a[href^="/abs/"]'):
        path = a.get("href", "")
        if re.fullmatch("/abs/" + re.escape(article[1]) + r"v\d+", path) and (
            not article[2] or path.endswith(article[2])
        ):
            return "https://arxiv.org" + path
    return None


def _fetch(url, origin, accepted, deadline, limit, *, exact=False):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ImportFailure("配图处理超时")
    raw, _, final_url = download(url, origin=origin, accepted_media=accepted, max_bytes=limit, timeout=min(4, remaining))
    if exact and final_url != url:
        declared = re.fullmatch(r"(https://assets\.new\.siemens\.com/siemens/assets/api/uuid:[0-9a-f-]{36})/([\w.-]+)", url)
        if not declared or not re.fullmatch(re.escape(declared[1]) + r"/width:\d{1,5}/" + re.escape(declared[2]), final_url):
            raise ImportFailure("原文或原图重定向到了其他地址")
    return raw


def _publisher_asset_id(row, url):
    if row.get("reviewed_sha256"):
        return ("reviewed", row["asset"]) if original_asset_url(url) == row["asset"] else None
    page, asset = urlsplit(row["source_url"]), urlsplit(url)
    if (row["ambiguous"] or row["vector"] or THIRD_PARTY.search(row["caption"]) or page.scheme != "https"
            or asset.scheme != "https" or asset.username or asset.password or asset.port or page.netloc == "arxiv.org"):
        return None
    path = asset.path
    if page.netloc == "www.seeq.com" and (match := SEEQ_SCREENSHOT.fullmatch(url)):
        if not (row["context_only"] and row["wp_image"]):
            return None
        path = match[1]
    elif page.netloc in {"www.emqx.com", "emqx.com"} and asset.netloc == "assets.emqx.com":
        if not re.fullmatch(r"/images/[a-zA-Z0-9_-]+\.(?:png|webp|jpe?g)", path, re.I):
            return None
    elif page.netloc == asset.netloc == "litmus.io" and path == "/_next/image":
        target = parse_qs(asset.query).get("url", [])
        if len(target) != 1 or not (match := re.fullmatch(r"https://images\.ctfassets\.net/7xdd0wzmxlfo/([\w-]+)/[\w-]+/([\w.-]+)", target[0])):
            return None
        path = "/".join(match.groups())
    elif page.netloc == "press.siemens.com" and asset.netloc == "assets.new.siemens.com":
        if not re.fullmatch(r"/siemens/assets/api/uuid:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/[\w.-]+\.(?:png|webp|jpe?g)", path, re.I):
            return None
    elif page.netloc != asset.netloc or not (row["wp_image"] or row["figure_caption"]) or not re.search(r"\.(?:png|webp|jpe?g)$", path, re.I):
        return None
    path = re.sub(r"/rev-[0-9a-f]{6,64}/", "/", path)
    return asset.netloc, re.sub(r"-(?:\d+x\d+|scaled)(?=\.[^.]+$)", "", path)


def _publisher_raster(url, dimensions, deadline, reviewed_sha256=None, reviewed_rgba_sha256=None):
    raw = _fetch(url, urlsplit(url).netloc, RASTER_MEDIA, deadline, settings.import_max_bytes, exact=True)
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG", "WEBP")) as image:
            width, height = image.size
            if width < 220 or height < 100 or width * height > 25_000_000 or getattr(image, "is_animated", False):
                return False
            if reviewed_sha256:
                if image.size != tuple(dimensions):
                    return False
                if hashlib.sha256(raw).hexdigest() != reviewed_sha256:
                    oriented = ImageOps.exif_transpose(image)
                    return (oriented.size == tuple(dimensions)
                            and hashlib.sha256(oriented.convert("RGBA").tobytes()).hexdigest() == reviewed_rgba_sha256)
            elif all(str(value).isdigit() and int(value) > 0 for value in dimensions):
                expected_width, expected_height = map(int, dimensions)
                if abs(width * expected_height / (height * expected_width) - 1) > 0.03:
                    return False
            image.load()
            return True
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return False


def _asset_choices(row):
    return {asset: identity for asset in row.get("asset_candidates", [row["asset"]])
            if (identity := _publisher_asset_id(row, asset))}


def _canonical_article_matches(soup, url):
    try:
        return all(canonical_url(urljoin(url, link["href"])) == url
                   for link in soup.select('head link[rel~="canonical"][href]'))
    except ValueError:
        return False


def _refresh_publisher_previews(rows, url, deadline, result, previous):
    targets = [(row, set(choices.values())) for row in rows[:4] if (choices := _asset_choices(row))]
    if not targets:
        return
    result["refresh_publisher_images"] = True
    try:
        raw = _fetch(url, urlsplit(url).netloc, HTML_MEDIA, deadline, settings.import_max_bytes, exact=True)
        current = BeautifulSoup(raw, "html.parser")
        if not _canonical_article_matches(current, url):
            result["unavailable_previews"] = [{"source_url": url, "reason": "当前原文的规范地址已改变"}]
            return
        live_rows = _html_figures(current, url)
    except ImportFailure as err:
        if any(marker in str(err) for marker in ("HTTP 404", "HTTP 410", "重定向到了其他地址", "离开原文")):
            result["unavailable_previews"] = [{"source_url": url, "reason": str(err)[:160]}]
            return
        result.update(retry=True, reason=str(err)[:160])
        live_rows = None
    verified = 0
    last_error = None
    for row, identities in targets:
        transient = None
        retain_prior = False
        row["preview"] = {}
        prior = next((link.get("preview_url", "") for link in previous.get("links", [])
                      if link["source_url"] == row["source_url"] and link["caption"] == row["caption"]), "")
        if not prior or _publisher_asset_id(row, prior) not in identities:
            prior = ""
        prior_stamp = previous.get("preview_verified_at", {}).get(prior) if prior else None
        if prior_stamp and datetime.fromisoformat(prior_stamp) < datetime.now(timezone.utc) - timedelta(days=2):
            prior_stamp = None
        if live_rows is None:
            candidates = [prior] if not row.get("reviewed_sha256") or prior_stamp else []
        else:
            matches = [[asset for asset, ident in _asset_choices(live).items() if ident in identities]
                       for live in live_rows if live["wp_image"] == row["wp_image"] and live["caption"] == row["caption"]
                       and live["source_url"] == row["source_url"]]
            matches = [assets for assets in matches if assets]
            candidates = matches[0][:4] if len(matches) == 1 else []
        for asset in candidates:
            if not asset:
                continue
            try:
                if not _publisher_raster(asset, row["dimensions"], deadline,
                                         row.get("reviewed_sha256"), row.get("reviewed_rgba_sha256")):
                    continue
                checked = (prior_stamp if live_rows is None and row.get("reviewed_sha256")
                           else datetime.now(timezone.utc).isoformat())
                result.setdefault("preview_verified_at", {})[asset] = checked
                verified += 1
            except ImportFailure as err:
                if any(marker in str(err) for marker in ("HTTP 404", "HTTP 410", "内容类型", "大小限制", "重定向到了其他地址", "离开原文", "保留地址")):
                    continue
                transient = str(err)[:160]
                if asset == prior and prior_stamp and "HTTP 403" not in str(err):
                    retain_prior = True
                continue
            row["preview"] = {"preview_url": asset, "preview_kind": "raster"}
            break
        if not row["preview"] and transient:
            last_error = transient
            if retain_prior:
                row["preview"] = {"preview_url": prior, "preview_kind": "raster"}
                result.setdefault("preview_verified_at", {})[prior] = prior_stamp
        if not row["preview"]:
            result.setdefault("unavailable_previews", []).append({
                "source_url": row["source_url"], "caption": row["caption"],
                "reason": transient or "当前原文未能确认可打开的同一张图",
            })
        if verified >= MAX_IMAGES:
            break
    if last_error and verified < MAX_IMAGES:
        result.update(retry=True, reason=last_error)


def _original_preview(row, arxiv_version=None):
    """Return a publisher-hosted image for an explicit reader tap."""
    if not row["asset"] or row["ambiguous"]:
        return {}
    page, asset = urlsplit(row["source_url"]), urlsplit(row["asset"])
    if asset.scheme != "https" or asset.username or asset.password or asset.port:
        return {}
    arxiv = re.fullmatch(r"/html/(\d{4}\.\d{4,5})(v\d+)?/?", page.path)
    if page.netloc == asset.netloc == "arxiv.org" and arxiv:
        paper = re.fullmatch(r"/html/(\d{4}\.\d{4,5})(v\d+)/[^?#]+", asset.path)
        version = arxiv_version or (arxiv[1] + arxiv[2] if arxiv[2] else None)
        if not paper or paper[1] != arxiv[1] or paper[1] + paper[2] != version:
            return {}
        name = asset.path.lower()
        if row["vector"] and name.endswith(".svg"):
            return {"preview_url": row["asset"], "preview_kind": "svg"}
        if not name.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
            return {}
    else:
        return {}
    return {"preview_url": row["asset"], "preview_kind": "raster"}


def _remember(result, row, key=None, creator="", license_url=""):
    ref = {"caption": row["caption"][:600], "source_url": row["source_url"]}
    link = {**ref, **row.get("preview", {})}
    if link not in result["links"] and len(result["links"]) < 4:
        result["links"].append(link)
    if key and all(image["key"] != key for image in result["images"]):
        result["images"].append({**ref, "key": key, "attribution": creator, "license": license_url})


def _html(raw, url, deadline, result, previous=None):
    soup = BeautifulSoup(raw, "html.parser")
    if supplemental := linked_manual_figures(soup, url):
        result["supplemental_links"] = supplemental
    rows = _html_figures(soup, url)
    if not rows:
        if candidate := _lead_for_review(soup, url):
            result["review_candidates"] = [candidate]
        return
    origin = urlsplit(url).netloc
    credit = _credits(soup)
    doc_license = soup.select_one('head link[rel~="license"][href]')
    rights = _license_url(doc_license["href"]) if doc_license else ""
    if origin != "arxiv.org" and _canonical_article_matches(soup, url):
        targets = [row for row in rows if row.get("reviewed_sha256")] if rights and credit else rows
        _refresh_publisher_previews(targets, url, deadline, result, previous or {})
    abstract = _arxiv_abstract(url, soup)
    # arXiv includes the version's license outside the submitted article in its own infobox.
    notice = soup.select_one("#infobox > a#license-tr")
    archived_notice = (
        _clean(notice.get_text(" ", strip=True)) if abstract and notice
        and notice.get("href") == "https://info.arxiv.org/help/license/index.html#licenses-available"
        else ""
    )
    if archived_notice == "License: CC BY 4.0":
        rights = rights or "https://creativecommons.org/licenses/by/4.0/"
    if not rights and abstract and not archived_notice:
        try:
            abstract_html = BeautifulSoup(
                _fetch(abstract, origin, HTML_MEDIA, deadline, 1_000_000), "html.parser"
            )
            license_tag = abstract_html.select_one(".abs-license a[href]")
            identity = abstract_html.select_one('meta[property="og:url"][content]')
            if identity and identity["content"] == abstract and license_tag:
                rights = _license_url(license_tag["href"])
                credit = _credits(abstract_html) or credit
        except ImportFailure as err:
            if not any(t in str(err) for t in ("HTTP 404", "HTTP 403", "离开原文", "保留地址")):
                result.update(retry=True, reason=str(err)[:160])
    arxiv_version = abstract.rsplit("/", 1)[1] if abstract else None
    for row in rows:
        if arxiv_version:
            anchor = urlsplit(row["source_url"]).fragment
            row["source_url"] = "https://arxiv.org/html/" + arxiv_version + ("#" + anchor if anchor else "")
        row.setdefault("preview", _original_preview(row, arxiv_version))
        _remember(result, row)
        license_url = _license_url(row["figure_license"]) if row["figure_license"] is not None else rights
        if (
            not license_url
            or (origin == "arxiv.org" and not row["preview"])
            or row.get("context_only")
            or not credit
            or row["ambiguous"]
            or THIRD_PARTY.search(row["caption"])
            or urlsplit(row["asset"]).netloc != origin
            or urlsplit(row["asset"]).scheme != "https"
        ):
            continue
        try:
            if row["vector"]:
                if row["preview"].get("preview_kind") != "svg":
                    continue
                from .licensed_svg import rasterize

                raw = _fetch(row["asset"], origin, frozenset({"image/svg+xml"}), deadline, 1_000_000)
                png = rasterize(raw, deadline)
                key = _store(png) if png else None
            else:
                key = _store(_fetch(row["asset"], origin, RASTER_MEDIA, deadline, 5_000_000))
        except ImportFailure as err:
            if not any(
                t in str(err)
                for t in ("HTTP 404", "HTTP 403", "内容类型", "大小限制", "离开原文", "保留地址")
            ):
                result.update(retry=True, reason=str(err)[:160])
            continue
        if key:
            _remember(result, row, key, credit, license_url)
        if len(result["images"]) >= MAX_IMAGES:
            break
    if not result["images"] and not any(link.get("preview_url") for link in result["links"]):
        if not any(row.get("reviewed_sha256") for row in rows) and (candidate := _lead_for_review(soup, url)):
            result["review_candidates"] = [candidate]


def _pdf_pages(path, first, last, *, images, deadline):
    converter = shutil.which("pdftohtml")
    limiter = shutil.which("prlimit")
    if not converter or not limiter:
        raise OSError("PDF 配图处理需要 pdftohtml 和 prlimit")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("PDF 配图处理超时")
    args = [
        limiter,
        "--as=536870912",
        "--fsize=20000000",
        "--cpu=8",
        "--",
        converter,
        "-q",
        "-xml",
        "-zoom",
        "1",
        "-f",
        str(first),
        "-l",
        str(last),
        "-stdout",
        "-dataurls" if images else "-i",
        str(path),
    ]
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as out:
        subprocess.run(args, cwd=work, stdout=out, stderr=subprocess.DEVNULL, check=True, timeout=remaining)
        out.seek(0)
        return ElementTree.parse(out).getroot().findall("page")


def _pdf_license(page, path):
    from pypdf import PdfReader

    lines = [_clean("".join(t.itertext())) for t in page.findall("text")]
    text = " ".join(lines)
    for i, line in enumerate(lines):
        start = re.search(r"This is an open[- ]access article distributed under the terms", line, re.I)
        if start and re.search(
            r"Creative Commons Attribution 3\.0 United States Licen[cs]e", " ".join(lines[i : i + 4]), re.I
        ):
            author = line[: start.start()].strip(" .")
            if 2 <= len(author) <= 240 and not re.search(r"article|journal|rights reserved", author, re.I):
                return "https://creativecommons.org/licenses/by/3.0/us/", author
    match = re.search(
        r"This (?:work|article) is licensed under (?:a |the )?Creative Commons Attribution ([234]\.0) (?:International )?Licen[cs]e",
        text,
        re.I,
    )
    if match:
        metadata = PdfReader(path).metadata
        author = _clean(metadata.author) if metadata else ""
        return "https://creativecommons.org/licenses/by/" + match[1] + "/", author
    return "", ""


def _box(el):
    return tuple(float(el.get(k, 0)) for k in ("left", "top", "width", "height"))


def _captions(page):
    lines = page.findall("text")
    for i, line in enumerate(lines):
        caption = _clean("".join(line.itertext()))
        if not FIGURE.match(caption):
            continue
        left, top, width, height = _box(line)
        last_top = top
        step = None
        for other in lines[i + 1 : i + 12]:
            x, y, w, h = _box(other)
            value = _clean("".join(other.itertext()))
            delta = y - last_top
            same_alignment = abs(x - left) <= 18 or abs(x + w / 2 - left - width / 2) <= 10
            credit_line = bool(
                re.match(r"(?:source|credit|courtesy|adapted|reproduced|copyright|©)\b", value, re.I)
            )
            if (
                not value
                or FIGURE.match(value)
                or not same_alignment
                or delta <= 0
                or (
                    not credit_line
                    and (
                        line.get("font") != other.get("font")
                        or delta > height * 1.28
                        or (step is not None and delta > step * 1.24)
                        or (
                            re.search(r"[.!?。！？][)\]]?$", caption)
                            and not re.match(r"(?:\([a-z]\)|Left:|Right:)", value, re.I)
                        )
                    )
                )
                or delta > height * 1.6
            ):
                break
            caption += ("" if caption.endswith("-") else " ") + value
            step = delta
            last_top = y
        yield (left, top, width, height), caption


def _pdf_image(page, caption_box):
    x, y, w, _ = caption_box
    matches = []
    for img in page.findall("image"):
        left, top, width, height = _box(img)
        overlap = min(x + w, left + width) - max(x, left)
        if width >= 70 and height >= 45 and -1 <= y - top - height <= 28 and overlap >= min(w, width) * 0.65:
            matches.append(img)
    if len(matches) != 1:
        return None
    image = matches[0]
    # Avoid publishing one panel from a composite figure with a shared caption.
    x0, y0, w0, h0 = _box(image)
    for neighbor in page.findall("image"):
        if neighbor is image:
            continue
        x1, y1, w1, h1 = _box(neighbor)
        if (
            w1 >= 30
            and h1 >= 24
            and min(y0 + h0, y1 + h1) - max(y0, y1) > min(h0, h1) * 0.5
            and max(x0, x1) - min(x0 + w0, x1 + w1) < 16
        ):
            return None
    value = image.get("src", "")
    match = re.fullmatch(r"data:image/(?:jpeg|png);base64,([A-Za-z0-9+/=]+)", value)
    if not match or len(match[1]) > 7_000_000:
        return None
    return _store(base64.b64decode(match[1], validate=True))


def _publisher_pdf_figures(pages, url, deadline, result):
    from . import mdpi_figures

    metadata_url = mdpi_figures.metadata_url(url)
    if not metadata_url:
        return []
    try:
        raw = _fetch(metadata_url, "mdpi-res.com", frozenset({"application/xml", "text/xml"}), deadline, 2_000_000)
    except ImportFailure as err:
        if not any(reason in str(err) for reason in ("HTTP 404", "HTTP 403", "内容类型", "大小限制")):
            result.update(retry=True, reason=str(err)[:160])
        return []
    return mdpi_figures.match(raw, pages, _license_url)


def _pdf(path, url, title, deadline, result):
    pages = _pdf_pages(path, 1, settings.import_max_pages, images=False, deadline=deadline)
    if not pages:
        return
    rights, author = _pdf_license(pages[0], path)
    candidates = []
    for page in pages:
        number = int(page.get("number"))
        for box, label in _captions(page):
            score = _rank(label, title)
            if score >= 0:
                candidates.append((score, number, box, label, rights, author))
    if not candidates:
        for number, box, label, license_url, credit in _publisher_pdf_figures(pages, url, deadline, result):
            score = _rank(label, title)
            if score >= 0:
                candidates.append((score, number, box, label, license_url, credit))
    rendered = {}
    for _, number, box, label, rights, author in sorted(candidates, key=lambda row: row[0], reverse=True):
        row = {"caption": label, "source_url": f"{url}#page={number}"}
        _remember(result, row)
        if not author or not rights or THIRD_PARTY.search(label):
            continue
        if number not in rendered and len(rendered) < 6:
            [rendered[number]] = _pdf_pages(path, number, number, images=True, deadline=deadline)
        if number in rendered:
            key = _pdf_image(rendered[number], box)
            if key:
                _remember(result, row, key, author, rights)
        if len(result["images"]) >= MAX_IMAGES:
            return


def collect_document_images(version):
    """Write a complete per-version manifest. It is safe to retry after a transient failure."""
    if not ID.fullmatch(version.id):
        raise ValueError("原文版本编号无效")
    deadline = time.monotonic() + 15
    result = {"revision": FIGURE_REVISION, "status": "empty", "images": [], "links": []}
    previous = read_document_images(version.id)
    try:
        url = canonical_url(version.final_url)
        media = version.media_type
        expected_path = rf"originals/[0-9a-f]{{64}}\.{('pdf' if media == 'application/pdf' else 'html')}"
        if not re.fullmatch(expected_path, version.raw_path):
            raise ValueError("原文存储路径无效")
        path = (settings.data_dir / version.raw_path).resolve()
        if (
            path.parent != (settings.data_dir / "originals").resolve()
            or path.stat().st_size > settings.import_max_bytes
        ):
            raise ValueError("原文不在允许的目录或大小超过限制")
        if media in HTML_MEDIA:
            _html(path.read_bytes(), url, deadline, result, previous)
        elif media == "application/pdf":
            _pdf(path, url, getattr(version, "title", ""), deadline, result)
    except (OSError, subprocess.SubprocessError, ElementTree.ParseError) as err:
        result.update(retry=True, reason=type(err).__name__)
    except (ValueError, binascii.Error) as err:
        result["reason"] = type(err).__name__
    retry = result.pop("retry", False)
    if retry:
        for row in previous["images"]:
            if len(result["images"]) < MAX_IMAGES:
                _remember(result, row, row["key"], row["attribution"], row["license"])
        result["status"] = "retry"
    elif result["images"]:
        result["status"] = "ready"
    elif result["links"] or result.get("supplemental_links"):
        result["status"] = "references"
    elif result.get("review_candidates"):
        result["status"] = "needs_review"
    result["checked_at"] = datetime.now(timezone.utc).isoformat()
    _atomic(_root() / "documents" / (version.id + ".json"), json.dumps(result, ensure_ascii=False).encode())
    return result
