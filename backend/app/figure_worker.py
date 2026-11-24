"""Refresh original figures for published articles without altering their editorial versions."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
import fcntl
import json
import logging

from sqlalchemy import select

from .article_images import FIGURE_REVISION, collect_document_images, read_document_images
from .config import settings
from .db import SessionLocal
from .models import Article, ArticleVersion, DocumentVersion, now
from .reader_figures import document_ids_by_article
from .worker import celery

logger = logging.getLogger(__name__)


def next_documents(limit):
    with SessionLocal() as db:
        versions = db.scalars(
            select(ArticleVersion)
            .join(Article, Article.id == ArticleVersion.article_id)
            .where(Article.status == "published", Article.published_version == ArticleVersion.number)
            .order_by(Article.first_published_at.desc(), Article.id)
        ).all()
        doc_ids = dict.fromkeys(
            doc for docs in document_ids_by_article(db, versions).values() for doc in docs
        )
        pending, retries = [], []
        retry_before = (now() - timedelta(hours=6)).timestamp()
        refresh_before = (now() - timedelta(days=1)).timestamp()
        for doc_id in doc_ids:
            manifest = read_document_images(doc_id)
            if manifest["status"] == "missing" or manifest.get("revision") != FIGURE_REVISION:
                pending.append(doc_id)
            elif manifest["status"] == "retry" or manifest.get("refresh_publisher_images"):
                stamp = datetime.fromisoformat(manifest["checked_at"].replace("Z", "+00:00")).timestamp()
                if stamp <= (retry_before if manifest["status"] == "retry" else refresh_before):
                    retries.append((stamp, doc_id))
        selected = (pending + [doc_id for _, doc_id in sorted(retries)])[:limit]
        return [db.get(DocumentVersion, doc_id) for doc_id in selected]


def refresh_figures(limit):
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
    return dict(counts)


@celery.task(name="industrial_intel.article_figures_tick", ignore_result=True)
def article_figures_tick():
    return refresh_figures(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="处理已发布文章所引原文的配图")
    parser.add_argument("--limit", type=int, default=2)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit 须为正整数")
    print(json.dumps(refresh_figures(args.limit), ensure_ascii=False))
