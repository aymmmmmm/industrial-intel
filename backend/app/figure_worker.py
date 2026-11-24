"""Refresh original figures for published articles without altering their editorial versions."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
import fcntl
import json
import logging

from sqlalchemy import select

from .article_images import FIGURE_REVISION, _atomic, collect_document_images, read_document_images
from .config import settings
from .db import SessionLocal
from .models import Article, ArticleVersion, DocumentVersion, now
from .reader_figures import document_ids_by_article
from .supplemental_figures import refresh_supplemental_figures, supplemental_issues
from .worker import celery

logger = logging.getLogger(__name__)


def _published_documents(db):
    versions = db.scalars(
        select(ArticleVersion)
        .join(Article, Article.id == ArticleVersion.article_id)
        .where(Article.status == "published", Article.published_version == ArticleVersion.number)
        .order_by(Article.first_published_at.desc(), Article.id)
    ).all()
    return dict.fromkeys(doc for docs in document_ids_by_article(db, versions).values() for doc in docs)


def next_documents(limit):
    with SessionLocal() as db:
        pending, outdated, retries = [], [], []
        retry_before = (now() - timedelta(hours=6)).timestamp()
        refresh_before = (now() - timedelta(days=1)).timestamp()
        for doc_id in _published_documents(db):
            manifest = read_document_images(doc_id)
            if manifest["status"] == "missing":
                pending.append(doc_id)
            elif manifest.get("revision") != FIGURE_REVISION:
                outdated.append(doc_id)
            elif manifest["status"] == "retry" or manifest.get("refresh_publisher_images"):
                try:
                    stamp = datetime.fromisoformat(manifest["checked_at"].replace("Z", "+00:00")).timestamp()
                except (KeyError, ValueError, AttributeError):
                    stamp = 0
                if stamp <= (retry_before if manifest["status"] == "retry" else refresh_before):
                    retries.append((stamp, doc_id))
        selected = (pending + outdated + [doc_id for _, doc_id in sorted(retries)])[:limit]
        return [db.get(DocumentVersion, doc_id) for doc_id in selected]


def refresh_figures(limit, supplement_limit=0):
    counts = Counter()
    settings.data_dir.mkdir(exist_ok=True, parents=True)
    with (settings.data_dir / "article-figures.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"busy": True}
        for document in next_documents(limit):
            try:
                counts[collect_document_images(document)["status"]] += 1
            except (OSError, ValueError):
                logger.exception("Could not process figures for document %s", document.id)
                counts["error"] += 1
        if supplement_limit:
            counts.update({"manual_" + key: n for key, n in refresh_supplemental_figures(supplement_limit).items()})
    return dict(counts)


def figure_status():
    with SessionLocal() as db:
        documents = _published_documents(db)
        candidates, retries, unavailable = [], [], []
        for doc_id in documents:
            manifest = read_document_images(doc_id)
            candidates.extend({"document_id": doc_id, **row} for row in manifest.get("review_candidates", []))
            unavailable.extend({"document_id": doc_id, **row} for row in manifest.get("unavailable_previews", []))
            if manifest["status"] == "retry":
                retries.append({"document_id": doc_id, "reason": manifest.get("reason", "")})
    return {"documents": len(documents), "review_candidates": candidates, "retries": retries,
            "unavailable_previews": unavailable, "manual_issues": supplemental_issues()}


@celery.task(name="industrial_intel.article_figures_tick", ignore_result=True)
def article_figures_tick():
    counts = refresh_figures(2, 1)
    if not counts.get("busy"):
        stamp = {"checked_at": now().isoformat(), "processed": counts, **figure_status()}
        _atomic(settings.data_dir / "operations" / "figure-tick.json", json.dumps(stamp, ensure_ascii=False).encode())
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="处理已发布文章所引原文的配图")
    parser.add_argument("--limit", type=int, default=2)
    parser.add_argument("--supplements", type=int, default=0, help="本次最多复核多少张到期的官方补充图")
    parser.add_argument("--status", action="store_true", help="列出待核对的题图、待重试原文和补充图故障")
    args = parser.parse_args()
    if args.limit < 0 or args.supplements < 0:
        parser.error("数量须为非负整数")
    print(json.dumps(figure_status() if args.status else refresh_figures(args.limit, args.supplements), ensure_ascii=False))
