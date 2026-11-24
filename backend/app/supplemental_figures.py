import json
import re
from functools import lru_cache
from urllib.parse import urldefrag, urljoin, urlsplit

from .config import PROJECT_ROOT
from .supplemental_health import current_link, health_issues, refresh_due


ARTICLE_BODY = '[itemprop="articleBody"], .post-body, .entry-content, .wp-block-post-content'
NON_CONTENT = re.compile(r"(?:^|[\s_-])(?:nav|navigation|menu|header|footer|sidebar|related|breadcrumb|help)(?:$|[\s_-])", re.I)


@lru_cache(maxsize=1)
def _catalog():
    path = PROJECT_ROOT / "skills" / "article-figures" / "supplemental-sources.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _publisher_origin(url):
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.lower()}"


def _is_article_link(anchor):
    for tag in (anchor, *anchor.parents):
        if tag.name in {"header", "footer", "nav", "aside", "template"} or tag.has_attr("hidden"):
            return False
        if tag.get("role", "").lower() in {"navigation", "menu", "complementary", "contentinfo", "banner"}:
            return False
        labels = " ".join([tag.get("id", ""), *tag.get("class", ())])
        if tag.get("aria-hidden", "").lower() == "true" or NON_CONTENT.search(labels):
            return False
    return bool(anchor.get_text(strip=True))


def _approved_pages(figure):
    source = figure["source_url"]
    return {source, urldefrag(source).url}


def linked_manual_figures(soup, source_url):
    origin = _publisher_origin(source_url)
    figures = [figure for figure in _catalog() if origin in figure["publisher_origins"]]
    if not figures:
        return []
    article = soup.select_one("article")
    body = (article or soup).select_one(ARTICLE_BODY) or article
    if not body:
        return []
    hrefs = set()
    for anchor in body.select("p a[href], li a[href]"):
        if _is_article_link(anchor):
            try:
                hrefs.add(urljoin(source_url, anchor["href"].strip()))
            except ValueError:
                continue
    matches = []
    for figure in figures:
        hits = hrefs & _approved_pages(figure)
        if hits:
            matches.append({
                "catalog_id": figure["id"], "cited_from_url": source_url,
                "cited_manual_url": figure["source_url"] if figure["source_url"] in hits else min(hits),
            })
    return matches


def supplemental_links(article_id, document_version_id, document_links=()):
    matching = [
        row for row in _catalog()
        if (row.get("article_id") == article_id and row.get("document_version_id") == document_version_id)
        or any(
            link["catalog_id"] == row["id"]
            and _publisher_origin(link["cited_from_url"]) in row["publisher_origins"]
            and link["cited_manual_url"] in _approved_pages(row)
            for link in document_links
        )
    ]
    return [current_link(row) for row in matching]


def refresh_supplemental_figures(limit=None):
    return refresh_due(_catalog(), limit)


def supplemental_issues():
    return health_issues(_catalog())
