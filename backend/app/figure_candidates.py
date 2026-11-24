"""Read the alternatives a publisher declares for a single HTML image."""

import math
import re
from urllib.parse import unquote, urljoin, urlsplit

from .extraction import ImportFailure, canonical_url


_SRCSETS = ("data-srcset", "nitro-lazy-srcset", "srcset")
_SOURCES = ("data-src", "nitro-lazy-src", "data-lazy-src", "src")
_MOBILE_WIDTH = 1024
_UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", re.I)
_SRCSET_TOKEN = re.compile(r"[\s,]*([^\s,]\S*)")
_PLACEHOLDER = re.compile(
    r"(?:^|[-_./])(?:placeholder|spacer|transparent|blank|tracking|pixel|1x1|logo|avatar|icon)(?:$|[-_./])",
    re.I,
)


def _srcset(value):
    # URLs may contain commas (including data URLs and image transformation parameters).
    cursor = 0
    while match := _SRCSET_TOKEN.match(value, cursor):
        raw = match[1]
        cursor = match.end()
        if raw.endswith(","):
            yield raw.rstrip(","), ""
        else:
            end = value.find(",", cursor)
            if end == -1:
                end = len(value)
            yield raw, value[cursor:end].strip()
            cursor = end + 1


def _width(descriptor):
    if not descriptor:
        return 0
    if re.fullmatch(r"[1-9]\d{0,5}w", descriptor):
        return int(descriptor[:-1])
    if re.fullmatch(r"(?:\d+(?:\.\d+)?|\.\d+)x", descriptor):
        density = float(descriptor[:-1])
        if 0 < density <= 16:
            return density * 480
    return None


def _target(raw, page):
    if not raw or raw.startswith(("#", "?")) or raw.lower().startswith("data:") or re.search(r"\s", raw):
        return None
    try:
        url = canonical_url(urljoin(page, raw))
        path = unquote(urlsplit(url).path)
    except (ValueError, ImportFailure):
        return None
    if _PLACEHOLDER.search(path) or path.lower().endswith((".avif", ".ico")):
        return None
    return url


def _mobile_media(value):
    if not value.strip():
        return True
    for alternative in value.casefold().split(","):
        for term in re.split(r"\s+and\s+", alternative.strip()):
            if term in {"screen", "all"}:
                continue
            width = re.fullmatch(r"\(\s*(min|max)-width\s*:\s*(\d{1,5})px\s*\)", term)
            if not width:
                break
            limit = int(width[2])
            if (width[1] == "max" and limit < 390) or (width[1] == "min" and limit > 390):
                break
        else:
            return True
    return False


def captioned_zoom(img, page):
    name, uuid = img.get("data-name", ""), img.get("data-uuid", "")
    if not _UUID.fullmatch(uuid) or not re.fullmatch(r"[\w ().-]+\.(?:jpe?g|png|webp)", name, re.I):
        return None
    group = img.find_parent(class_="asset")
    if not group or group.find_all("img", limit=2) != [img]:
        return None
    captions = group.find_all(class_="img-capture", recursive=False)
    zooms = group.select('.imgHolder .toolbar a[data-action="zoom"][href]')
    if len(captions) != 1 or not captions[0].get_text(strip=True) or len(zooms) != 1:
        return None
    button = zooms[0]
    toolbar = button.find_parent(class_="toolbar")
    if toolbar.parent is not img.parent or button.has_attr("download") or button["href"] != toolbar.get("data-url"):
        return None
    url = _target(button["href"], page)
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.query or not unquote(parts.path).endswith("/uuid:" + uuid + "/" + name):
        return None
    return url, captions[0]


def decorative_element(img):
    return (
        img.get("role") == "presentation"
        or img.has_attr("hidden") or img.get("aria-hidden") == "true"
        or any(word.casefold() in {"logo", "avatar", "icon", "tracking-pixel"} for word in img.get("class", []))
        or any(re.fullmatch(r"(?:0|1)(?:px)?", str(img.get(field, "")).strip()) for field in ("width", "height"))
    )


def original_asset_url(url):
    """Map a publisher-declared Seeq CDN rendition to its exact uploads path."""
    match = re.fullmatch(
        r"https://cdn-ilfamnp\.nitrocdn\.com/dYNyLkptyHOwReENgaawZGlaOYdhwjFJ/assets/images/optimized/"
        r"rev-[0-9a-f]+/(www\.seeq\.com/wp-content/uploads/[\w./%-]+)", url,
    )
    return "https://" + match[1] if match else url


def raster_candidates(img, page):
    picture = img.parent if img.parent and img.parent.name == "picture" else None
    sources = picture.find_all("source", recursive=False) if picture else []
    weights = {}
    for tag in [*sources, img]:
        if tag is not img and (
            tag.get("type", "").lower() not in {"", "image/jpeg", "image/png", "image/webp", "image/gif"}
            or not _mobile_media(tag.get("media", ""))
        ):
            continue
        for field in _SRCSETS:
            for raw, descriptor in _srcset(tag.get(field, "")):
                width = _width(descriptor)
                url = _target(raw, page)
                if url and width is not None and (width == 0 or width >= 220):
                    weight = (0, abs(math.log2(width / _MOBILE_WIDTH))) if width else (2, 0)
                    weights[url] = min(weight, weights.get(url, weight))
    for priority, field in enumerate(_SOURCES):
        url = _target(img.get(field, "").strip(), page)
        if url:
            weight = (-1, priority)
            weights[url] = min(weight, weights.get(url, weight))
    return sorted(weights, key=weights.get)
