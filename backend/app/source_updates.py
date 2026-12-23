"""定期核对已发布文章的原文：引用的句子是否还在，论文是否有新版本。只记录结果，不修改文章。"""

import logging
import re
from datetime import timedelta

from bs4 import BeautifulSoup
from sqlalchemy import func, select

from . import worker
from .content import audit, referenced_ids
from .extraction import ImportFailure, TransientImportFailure, download, parse_document
from .models import Article, ArticleVersion, AuditEntry, DocumentVersion, Evidence, Member, now
from .paper_source import arxiv_id

logger = logging.getLogger(__name__)
ACTION = "article.source_checked"
CHECK_EVERY = timedelta(days=7)
RETRY_AFTER = timedelta(days=1)
PUBLISHED_WITHIN = timedelta(days=60)


def _latest_checks(db):
    newest = (
        select(AuditEntry.target_id, func.max(AuditEntry.created_at).label("at"))
        .where(AuditEntry.action == ACTION)
        .group_by(AuditEntry.target_id)
        .subquery()
    )
    entries = db.scalars(
        select(AuditEntry)
        .join(newest, (AuditEntry.target_id == newest.c.target_id) & (AuditEntry.created_at == newest.c.at))
        .where(AuditEntry.action == ACTION)
    )
    return {entry.target_id: entry for entry in entries}


def _published(db, at):
    return db.execute(
        select(Article, ArticleVersion)
        .join(
            ArticleVersion,
            (ArticleVersion.article_id == Article.id) & (ArticleVersion.number == Article.published_version),
        )
        .where(Article.status == "published", Article.first_published_at >= at - PUBLISHED_WITHIN)
        .order_by(Article.first_published_at.desc())
    ).all()


def next_due(db, at):
    """返回一篇到期的文章及其引用，格式为 {原文地址: [引用句子]}。"""
    checks = _latest_checks(db)
    for article, version in _published(db, at):
        last = checks.get(article.id)
        if last and last.details.get("version") == version.number:
            wait = RETRY_AFTER if last.details.get("error") else CHECK_EVERY
            if at - last.created_at < wait:
                continue
        quotes = {}
        for evidence_id in referenced_ids(version.content):
            if evidence := db.get(Evidence, evidence_id):
                url = db.get(DocumentVersion, evidence.document_version_id).final_url
                quotes.setdefault(url, []).append(evidence.quote)
        return article.id, version.number, version.author_id, quotes
    return None


def _compact(text):
    return re.sub(r"\s+", "", text)


def _arxiv_change(identity):
    """编号带版本的论文内容不会变化，只核对是否发布了更新的版本。"""
    base, _, used = identity.partition("v")
    raw, _, _ = download("https://arxiv.org/abs/" + base)
    link = BeautifulSoup(raw, "html.parser").select_one("meta[name='citation_pdf_url']")
    latest = (arxiv_id(link.get("content", "")) or "").partition("v")[2] if link else ""
    if used.isdigit() and latest.isdigit() and int(latest) > int(used):
        return f"论文已更新到 v{latest}，文章依据的是 v{used}"
    return None


def source_change(url, quotes):
    """返回原文的变化说明；没有变化时返回 None。"""
    if identity := arxiv_id(url):
        return _arxiv_change(identity)
    try:
        raw, media, final_url = download(url)
    except TransientImportFailure:
        raise
    except ImportFailure as exc:
        return f"原文已无法读取：{exc}"
    body = _compact("".join(block["text"] for block in parse_document(raw, media, final_url=final_url)["blocks"]))
    missing = sum(_compact(quote) not in body for quote in quotes)
    return f"{len(quotes)} 处引用中有 {missing} 处在原文中找不到" if missing else None


@worker.celery.task(name="industrial_intel.source_update_tick")
def tick():
    """每次只核对一篇，避免集中访问来源网站。"""
    with worker.SessionLocal() as db:
        due = next_due(db, now())
    if not due:
        return
    article_id, version, author_id, quotes = due
    changes, error = [], None
    try:
        for url, cited in quotes.items():
            if reason := source_change(url, cited):
                changes.append({"url": url, "reason": reason})
    except ImportFailure as exc:
        error = str(exc)
    except Exception:
        logger.exception("Source update check failed for article %s", article_id)
        error = "核对过程异常，请查看日志"
    with worker.SessionLocal() as db:
        details = {"version": version, "changes": changes, "error": error}
        audit(db, db.get(Member, author_id), ACTION, article_id, details)
        db.commit()


def changed_articles(db, at):
    """列出最近一次核对发现原文有变化、且仍在展示同一版本的文章。"""
    checks = _latest_checks(db)
    result = []
    for article, version in _published(db, at):
        last = checks.get(article.id)
        if last and last.details.get("version") == version.number and last.details.get("changes"):
            result.append({"id": article.id, "title": article.title, "changes": last.details["changes"]})
    return result
