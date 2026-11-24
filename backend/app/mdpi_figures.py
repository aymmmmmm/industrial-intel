"""Match publisher JATS captions to Word-generated PDFs with separate text nodes for each word."""

import re
from urllib.parse import urlsplit
from xml.etree import ElementTree


def metadata_url(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "mdpi-res.com":
        return None
    if not re.fullmatch(r"/d_attachment/[a-z0-9-]+/([a-z0-9-]+)/article_deploy/\1\.pdf", parts.path):
        return None
    return "https://mdpi-res.com" + parts.path[:-4] + ".xml"


def _text(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def _caption_lines(page):
    lines = page.findall("text")
    for at, node in enumerate(lines):
        if _text(node) != "Figure":
            continue
        left, top, width, height = (float(node.get(k)) for k in ("left", "top", "width", "height"))
        right = left + width
        parts = ["Figure"]
        for word in lines[at + 1 : at + 100]:
            x, y = float(word.get("left")), float(word.get("top"))
            if abs(y - top) > 1 or not -2 <= x - right <= 8:
                break
            right = x + float(word.get("width"))
            value = _text(word)
            if value:
                parts.append(value)
        line = re.fullmatch(r"(Figure \d+)\. (.+)", " ".join(parts))
        if line:
            yield line[1], line[2], (left, top, right - left, height)


def match(raw, pages, normalize_license):
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        return []
    meta = root.find("./front/article-meta")
    if root.tag != "article" or meta is None:
        return []
    doi = _text(meta.find("article-id[@pub-id-type='doi']")).casefold()
    if not re.fullmatch(r"10\.3390/[a-z0-9]+", doi):
        return []
    first_page = " ".join(_text(line) for line in pages[0].findall("text")).casefold()
    if not re.search(
        r"(?<![\w./])" + re.escape(doi) + r"(?![\w./])", first_page.replace("https://doi.org/", " ")
    ):
        return []
    authors = []
    for name in meta.findall("./contrib-group/contrib[@contrib-type='author']/name"):
        given, family = _text(name.find("given-names")), _text(name.find("surname"))
        if not given or not family:
            return []
        authors.append(f"{given} {family}")
    license_urls = {
        node.get("{http://www.w3.org/1999/xlink}href", "")
        for node in meta.findall("./permissions/license/license-p/ext-link")
    }
    rights = normalize_license(license_urls.pop()) if len(license_urls) == 1 else ""
    by_label = {}
    for fig in root.iter("fig"):
        label = _text(fig.find("label"))
        caption = _text(fig.find("caption"))
        if not re.fullmatch(r"Figure \d+", label) or not caption:
            continue
        # Figure-level attribution, a separate license, or multipart artwork needs an individual review.
        restricted = (
            any(
                fig.find(".//" + field) is not None
                for field in ("attrib", "permissions", "copyright-statement")
            )
            or len(fig.findall(".//graphic")) != 1
            or fig.find(".//caption//xref[@ref-type='bibr']") is not None
        )
        by_label[label] = (caption, "" if restricted else rights, "; ".join(authors))

    matched = []
    for page in pages:
        for label, first_line, box in _caption_lines(page):
            if label not in by_label:
                continue
            caption, license_url, credit = by_label[label]
            words = first_line.split()
            if len(words) < 3 or not caption.casefold().startswith(first_line.casefold()):
                continue
            matched.append((int(page.get("number")), box, f"{label}. {caption}", license_url, credit))
    return matched
