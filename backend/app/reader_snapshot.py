"""Build the cloud reader's anonymous publication snapshot inside one database transaction."""

import base64
from functools import lru_cache
import gzip
import hashlib
import json
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select, text

from . import digest_api, digests, reader
from .article_images import _license_url, cached_image_path
from .db import get_db
from .models import DigestIssue
from .reader_figures import document_ids_by_article, reader_figures, source_qr
from .schemas import ArticleContent

router = APIRouter()
ARTICLE_LIMIT = 64
DIGEST_LIMIT = 20
MAX_RAW = 48 * 1024 * 1024
MAX_ASSETS = 16 * 1024 * 1024
EXPORT_LOCK = threading.Lock()
EVIDENCE = (
    "id document_version_id block_id quote claim nature conditions source_title url source_date locator"
)
FROZEN = "id event_id version_id version first_published_at approved_at"
ARTICLE = "id event_id status revision version published_version first_published_at updated_at"
DIGEST = "id kind edition window_start window_end timezone status revision version published_version first_published_at updated_at"


def select_fields(row, names):
    return {key: row[key] for key in names.split() if key in row}


def validated_content(raw, model):
    # Keep the published JSON shape, while rejecting unpublished extensions to its schema.
    model.model_validate(raw)
    return raw


def public_article(row, *, frozen=False):
    result = select_fields(row, FROZEN if frozen else ARTICLE)
    result["content"] = validated_content(row["content"], ArticleContent)
    result["sources"] = [select_fields(item, EVIDENCE) for item in row["sources"]]
    if "images" in row:
        result["images"] = [
            select_fields(image, "url caption source_url attribution license") for image in row["images"]
        ]
        result["image_references"] = [
            select_fields(ref, "caption source_url preview_url preview_kind source_qr_url")
            for ref in row["image_references"]
        ]
    if "diagram_preview" in row:
        result["diagram_preview"] = row["diagram_preview"]
    if not frozen:
        result.update(read_at=None, favorite=False)
    return result


def public_digest(db, issue):
    row = digest_api.member_detail(issue.id, None, db)
    result = select_fields(row, DIGEST)
    result["content"] = validated_content(row["content"], digests.DigestContent)
    result["sources"] = [public_article(source, frozen=True) for source in row["sources"]]
    result["checks"] = select_fields(row["checks"], "errors warnings")
    return result


@lru_cache(maxsize=512)
def public_qr(article_id, doc_id, key):
    return source_qr(article_id, doc_id, key)


def collect_assets(article, assets, size):
    for image in article["images"]:
        url = image["url"]
        _, doc_id, key = url.rsplit("/", 2)
        path = cached_image_path(doc_id, key)
        if not path or not _license_url(image["license"]) or not image["attribution"]:
            continue
        if url not in assets and size + path.stat().st_size <= MAX_ASSETS:
            raw = path.read_bytes()
            media = "image/png" if key.endswith(".png") else "image/jpeg"
            assets[url] = [media, base64.b64encode(raw).decode("ascii")]
            size += len(raw)
    for ref in article["image_references"]:
        url = ref.get("source_qr_url")
        if not url or url in assets or size >= MAX_ASSETS:
            continue
        _, doc_id, key, _ = url.rsplit("/", 3)
        raw = public_qr(article["id"], doc_id, key)
        if raw and size + len(raw) <= MAX_ASSETS:
            assets[url] = ["image/png", base64.b64encode(raw).decode("ascii")]
            size += len(raw)
    return size


def build_snapshot(db):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    if (
        db.scalar(select(func.count()).select_from(DigestIssue).where(DigestIssue.status == "published"))
        > 2000
    ):
        raise HTTPException(503, "已发布汇总超过副本目录容量")
    rows = reader.records(db)
    if len(rows) > 4000:
        raise HTTPException(503, "已发布文章超过副本目录容量")
    articles, assets, size = [], {}, 0
    archive_docs = document_ids_by_article(db, [version for _, version in rows[ARTICLE_LIMIT:]])
    for index, (article, version) in enumerate(rows):
        card = reader.card(article, version)
        item = {"card": card, "topics": reader.topics_for(version.content)}
        if index < ARTICLE_LIMIT:
            detail = public_article(reader.detail(article.id, None, db))
            item["detail"] = detail
            size = collect_assets(detail, assets, size)
            images = detail["images"]
        else:
            images = reader_figures(article.id, archive_docs[article.id])["images"]
        card.update(images=images[:1], diagram_preview=reader.diagram_preview(version.content))
        articles.append(item)
    cards = digest_api.member_list(True, None, 2000, 0, None, db)["items"]
    visible = []
    counts = {"daily": 0, "weekly": 0}
    for card in cards:
        kind = card["kind"]
        if counts[kind] < DIGEST_LIMIT:
            visible.append(public_digest(db, db.get(DigestIssue, card["id"])))
            counts[kind] += 1
    return {
        "format": 1,
        "articles": articles,
        "archive_search": len(rows) > ARTICLE_LIMIT,
        "digests": visible,
        "digest_cards": cards,
        "topics": reader.catalog(db, None, rows),
        "aliases": [select_fields(r, "id terms") for r in reader.TOPIC_RULES],
        "overview": reader.overview(None, db),
        "assets": assets,
    }


@router.get("/internal/reader-snapshot", include_in_schema=False)
def snapshot(request: Request, db=Depends(get_db)):
    if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
        raise HTTPException(403)
    if not EXPORT_LOCK.acquire(blocking=False):
        raise HTTPException(503, "正在核对公开副本")
    try:
        checked_at = int(time.time())
        data = jsonable_encoder(build_snapshot(db))
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > MAX_RAW:
            raise HTTPException(503, "公开内容超过副本容量")
        compressed = gzip.compress(raw, compresslevel=1, mtime=0)
        tag = '"' + hashlib.sha256(compressed).hexdigest() + '"'
        headers = {"ETag": tag, "X-Intel-Snapshot-At": str(checked_at), "Cache-Control": "no-store"}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return Response(compressed, media_type="application/gzip", headers=headers)
    finally:
        EXPORT_LOCK.release()
