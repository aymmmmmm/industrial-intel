"""Version-bound editorial approval and weekday publication before the daily digest."""

from datetime import datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import delete, func, select, update

from .auth import require_admin
from .content import audit, check_revision, latest_version, publication_checks, publish_version
from .db import get_db
from .generation import is_morning_fallback
from .models import (
    Article,
    ArticleVersion,
    EditorialReviewTask,
    GenerationTask,
    Member,
    PublicationPolicy,
    PublicationReview,
    ReaderArticleState,
    RevisionCandidate,
    now,
)
from .schemas import StrictModel
from .workdays import is_workday
from .worker import celery, SessionLocal

TZ = ZoneInfo("Asia/Shanghai")
PUBLISH_END = time(20)
# 草稿最后一次修改后，未发布时保留的时间。
DRAFT_RETENTION = timedelta(days=7)
router = APIRouter(prefix="/api/admin/publication")


class ReviewInput(StrictModel):
    expected_revision: int
    version: int
    decision: Literal["approved", "hold"]
    relevance: Literal["direct", "adjacent"]
    note: str = Field(min_length=10, max_length=4000)
    evidence_reviewed: bool = False


class SwitchInput(StrictModel):
    enabled: bool


def policy(db, lock=False):
    query = select(PublicationPolicy).where(PublicationPolicy.id == "team")
    return db.scalar(query.with_for_update() if lock else query)


def published_count(db, day):
    start = datetime.combine(day, time.min, TZ)
    return db.scalar(
        select(func.count())
        .select_from(Article)
        .where(Article.first_published_at >= start, Article.first_published_at < start + timedelta(days=1))
    )


def reason(db, article, version, review, day):
    if article.status != "draft":
        return "已发布" if article.status == "published" else "文章已撤回"
    if not review:
        return "尚未完成原文审核"
    if getattr(review, "automatic_error", ""):
        return review.automatic_error
    if review.decision not in {"approved", "automatic"}:
        return review.note
    if review.version != version.number:
        return "正文已修改，需重新审核"
    owner = db.get(Member, review.reviewed_by)
    if not owner or not owner.active or owner.role != "admin":
        return "审核管理员已停用"
    raw = version.content.get("source_date")
    if not raw:
        return "原始发布日期未知"
    try:
        age = (day - datetime.fromisoformat(raw).date()).days
    except (ValueError, TypeError):
        return "原始发布日期无效"
    if age < 0:
        return "原始发布日期在未来"
    if age > 30:
        return "原文已超过30天近期窗口"
    errors = publication_checks(db, version.content)["errors"]
    return "；".join(errors)


def rows(db, day, lock=False):
    query = select(Article).where(Article.status == "draft").order_by(Article.id)
    articles = db.scalars(query.with_for_update() if lock else query).all()
    result = []
    for a in articles:
        from .automatic_publication import article_review

        v = latest_version(db, a)
        review = article_review(db, a, v, db.get(PublicationReview, a.id))
        result.append((a, v, review, reason(db, a, v, review, day)))
    return result


def rank(row, fallback):
    a, v, review, _ = row
    return (
        review.relevance != "direct" or fallback,
        -datetime.fromisoformat(v.content["source_date"]).date().toordinal(),
        review.reviewed_at,
        a.id,
    )


def scheduled_items(db, candidates, capacity, *, manual=False):
    if capacity <= 0:
        return []
    ranked = [
        (row, is_morning_fallback(db, row[0].id, row[1].content))
        for row in candidates
    ]
    selected = []
    for row, fallback in sorted(ranked, key=lambda item: rank(*item)):
        if len(selected) >= capacity:
            break
        if fallback and not manual and len(selected) == capacity - 1:
            continue
        selected.append(row)
    return selected


def execute(db, at, *, manual=False):
    # Serializes all scheduled/manual queue runs before checking the daily count.
    p = policy(db, lock=True)
    if not p or not p.enabled:
        return {"published": [], "reason": "排期已暂停"}
    local = at.astimezone(TZ)
    if not is_workday(local.date()):
        return {"published": [], "reason": "非工作日不自动发布"}
    if not manual and not time(8) <= local.time() < PUBLISH_END:
        return {"published": [], "reason": "未到发布时段"}
    available = max(0, 3 - published_count(db, local.date()))
    selected = scheduled_items(
        db, (row for row in rows(db, local.date(), lock=True) if not row[3]), available, manual=manual
    )
    published = []
    for a, v, review, _ in selected:
        owner = db.get(Member, review.reviewed_by)
        publish_version(db, a, v, owner, at, automatic_review_id=getattr(review, "automatic_review_id", None))
        audit(
            db,
            owner,
            "article.scheduled_publish",
            a.id,
            {
                "version": v.number,
                "relevance": review.relevance,
                "day": str(local.date()),
                "manual": manual,
                "accepted_warnings": getattr(review, "accepted_warnings", 0),
            },
        )
        published.append(a.id)
    db.flush()
    return {"published": published, "reason": "" if published else "今日名额已满或没有合格文章"}


@router.get("")
def overview(_member=Depends(require_admin), db=Depends(get_db)):
    at = now().astimezone(TZ)
    day = at.date()
    p = policy(db)
    source = rows(db, day)
    eligible = [row for row in source if not row[3]]
    # After the daily publication window, remaining articles are projected into the next workday.
    cursor = day + timedelta(days=1) if at.time() >= PUBLISH_END else day
    planned = {}
    while eligible:
        if not is_workday(cursor):
            cursor += timedelta(days=1)
            continue
        candidates = [r for r in eligible if not reason(db, r[0], r[1], r[2], cursor)]
        if not candidates:
            break
        capacity = max(0, 3 - published_count(db, cursor))
        for r in scheduled_items(db, candidates, capacity):
            planned[r[0].id] = str(cursor)
            eligible.remove(r)
        cursor += timedelta(days=1)
    items = []
    for a, v, review, why in source:
        items.append(
            {
                "article_id": a.id,
                "title": a.title,
                "revision": a.revision,
                "version": v.number,
                "source_date": v.content.get("source_date"),
                "category": a.category,
                "decision": review.decision if review else "unreviewed",
                "relevance": review.relevance if review else None,
                "reviewed_version": review.version if review else None,
                "note": review.note if review else "",
                "reason": why or ("预计排期时已超30天窗口" if a.id not in planned else ""),
                "planned_date": planned.get(a.id) if p and p.enabled else None,
            }
        )
    items.sort(key=lambda item: (item["planned_date"] or "9999-12-31", item["title"]))
    return {
        "enabled": bool(p and p.enabled),
        "automatic_enabled": bool(p and p.automatic_enabled),
        "automatic_start_at": p.automatic_start_at if p else None,
        "timezone": "Asia/Shanghai",
        "time": "08:00",
        "daily_max": 3,
        "published_today": published_count(db, day),
        "items": items,
    }


@router.put("/enabled")
def switch(data: SwitchInput, member=Depends(require_admin), db=Depends(get_db)):
    p = policy(db, lock=True)
    if not p:
        p = PublicationPolicy(id="team", enabled=False)
        db.add(p)
    p.enabled = data.enabled
    audit(db, member, "publication.policy", member.id, {"enabled": data.enabled})
    db.commit()
    return {"enabled": p.enabled}


@router.put("/automatic")
def automatic_switch(data: SwitchInput, member=Depends(require_admin), db=Depends(get_db)):
    p = policy(db, lock=True)
    if not p:
        p = PublicationPolicy(id="team", enabled=False)
        db.add(p)
    p.automatic_enabled = data.enabled
    if data.enabled and not p.automatic_start_at:
        p.automatic_start_at = now()
    audit(
        db,
        member,
        "publication.automatic_policy",
        member.id,
        {
            "enabled": data.enabled,
            "start_at": str(p.automatic_start_at),
        },
    )
    db.commit()
    return {"enabled": p.automatic_enabled, "start_at": p.automatic_start_at}


@router.put("/reviews/{article_id}")
def review_article(article_id: str, data: ReviewInput, member=Depends(require_admin), db=Depends(get_db)):
    policy(db, lock=True)
    a = db.scalar(select(Article).where(Article.id == article_id).with_for_update())
    if not a:
        raise HTTPException(404, "文章不存在")
    check_revision(a, data.expected_revision)
    v = latest_version(db, a)
    if a.status != "draft" or data.version != v.number:
        raise HTTPException(409, "只可审核当前草稿版本")
    if data.decision == "approved":
        if not data.evidence_reviewed:
            raise HTTPException(422, "请先对照原文审核事实、数字和洞察边界")
        checks = publication_checks(db, v.content)
        if checks["errors"]:
            raise HTTPException(422, checks)
    row = db.get(PublicationReview, article_id)
    if not row:
        row = PublicationReview(article_id=article_id)
        db.add(row)
    for k in ["version", "decision", "relevance", "note"]:
        setattr(row, k, getattr(data, k))
    row.reviewed_by, row.reviewed_at = member.id, now()
    audit(db, member, "article.publication_review", article_id, data.model_dump())
    db.commit()
    return {"article_id": article_id, "decision": row.decision}


@router.post("/run")
def run(member=Depends(require_admin), db=Depends(get_db)):
    result = execute(db, now(), manual=True)
    audit(db, member, "publication.run", member.id, result)
    db.commit()
    return result


def stale_drafts(at):
    """查询满 7 天没有修改、从未发布，且没有审核或修订任务在执行的草稿。"""
    active = ("queued", "processing")
    reviewing = select(EditorialReviewTask.article_id).where(
        EditorialReviewTask.article_id.is_not(None), EditorialReviewTask.status.in_(active)
    )
    revising = (
        select(RevisionCandidate.article_id)
        .join(GenerationTask, GenerationTask.id == RevisionCandidate.task_id)
        .where(GenerationTask.status.in_(active))
    )
    return (
        select(Article)
        .where(
            Article.status == "draft",
            Article.published_version.is_(None),
            Article.first_published_at.is_(None),
            Article.updated_at < at - DRAFT_RETENTION,
            Article.id.not_in(reviewing),
            Article.id.not_in(revising),
        )
        .order_by(Article.id)
    )


def delete_stale_drafts(db, at):
    """删除过期草稿的正文和审核记录。保留事件和写稿记录，避免同一原文再次写稿。"""
    policy(db, lock=True)
    deleted = []
    for article in db.scalars(stale_drafts(at).with_for_update()).all():
        version = latest_version(db, article)
        audit(
            db,
            db.get(Member, version.author_id),
            "article.stale_draft_deleted",
            article.id,
            {"title": article.title, "event_id": article.event_id, "updated_at": article.updated_at.isoformat()},
        )
        db.execute(
            update(GenerationTask).where(GenerationTask.article_id == article.id).values(article_id=None)
        )
        for model in (
            RevisionCandidate,
            EditorialReviewTask,
            PublicationReview,
            ReaderArticleState,
            ArticleVersion,
        ):
            db.execute(delete(model).where(model.article_id == article.id))
        deleted.append(article.id)
        db.delete(article)
    db.flush()
    return deleted


@celery.task(name="industrial_intel.draft_cleanup_tick")
def draft_cleanup_tick():
    with SessionLocal() as db:
        deleted = delete_stale_drafts(db, now())
        db.commit()
        return {"deleted": len(deleted)}


@celery.task(name="industrial_intel.publication_tick")
def publication_tick():
    with SessionLocal() as db:
        result = execute(db, now())
        from .automatic_publication import publish_digests

        result["digests"] = publish_digests(db, now())
        db.commit()
        return result
