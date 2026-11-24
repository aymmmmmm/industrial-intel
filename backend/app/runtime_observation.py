"""Summarize recorded runs; future schedules are not evidence of completed cycles."""

from datetime import timedelta
from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only
from . import notifications
from .auth import require_admin
from .db import get_db
from .models import (
    Member,
    AuditEntry,
    DigestVersion,
    CollectionRun,
    CollectionItem,
    DigestTask,
    DigestIssue,
    DigestSchedule,
    Notification,
    DiscoverySearch,
    now,
)

router = APIRouter()


def observation(db):
    end = now()
    start = end - timedelta(days=7)
    earliest = db.scalar(select(func.min(CollectionRun.created_at)))
    schedule = db.get(DigestSchedule, "team")

    def counts(model, time_column):
        return dict(
            db.execute(
                select(model.status, func.count()).where(time_column >= start).group_by(model.status)
            ).all()
        )

    periods = []
    published = {}
    for entry, version in db.execute(
        select(AuditEntry, DigestVersion.number)
        .join(DigestIssue, DigestIssue.id == AuditEntry.target_id)
        .join(
            DigestVersion,
            (DigestVersion.issue_id == DigestIssue.id)
            & (DigestVersion.number == DigestIssue.published_version),
        )
        .where(
            AuditEntry.action == "digest.publish",
            DigestIssue.status == "published",
            AuditEntry.created_at >= start,
        )
        .order_by(AuditEntry.created_at)
    ):
        if entry.details.get("version") == version:
            published[entry.target_id] = entry.details.get("review_mode") == "automatic"
    for issue, task, published_task_id in db.execute(
        select(DigestIssue, DigestTask, DigestVersion.task_id)
        .join(DigestTask, DigestTask.issue_id == DigestIssue.id)
        .outerjoin(
            DigestVersion,
            (DigestVersion.issue_id == DigestIssue.id)
            & (DigestVersion.number == DigestIssue.published_version),
        )
        .options(
            load_only(
                DigestTask.id,
                DigestTask.status,
                DigestTask.automatic,
                DigestTask.error,
                DigestTask.created_at,
                DigestTask.finished_at,
            )
        )
        .where(DigestTask.created_at >= start)
        .order_by(DigestTask.created_at.desc())
        .limit(30)
    ):
        periods.append(
            {
                "kind": issue.kind,
                "edition": issue.edition,
                "window_end": issue.window_end.isoformat(),
                "automatic": task.automatic,
                "status": task.status,
                "error": task.error,
                "created_at": task.created_at.isoformat(),
                "finished_at": task.finished_at.isoformat() if task.finished_at else None,
                "published": issue.status == "published" and task.id == published_task_id,
                "published_automatically": task.id == published_task_id and published.get(issue.id, False),
            }
        )
    return {
        "checked_at": end.isoformat(),
        "window_start": start.isoformat(),
        "first_recorded_collection": earliest.isoformat() if earliest else None,
        "collection": counts(CollectionRun, CollectionRun.created_at),
        "collection_links_discovered": db.scalar(
            select(func.coalesce(func.sum(CollectionRun.discovered), 0)).where(
                CollectionRun.created_at >= start
            )
        ),
        "duplicate_links_skipped": db.scalar(
            select(func.coalesce(func.sum(CollectionRun.duplicates), 0)).where(
                CollectionRun.created_at >= start
            )
        ),
        "collected_items": counts(CollectionItem, CollectionItem.created_at),
        "notifications": counts(Notification, Notification.created_at),
        "notification_readiness": notifications.notification_readiness(db),
        "discovery": dict(
            db.execute(select(DiscoverySearch.status, func.count()).group_by(DiscoverySearch.status)).all()
        ),
        "periods": periods,
        "schedule_enabled": bool(schedule and schedule.enabled),
        "next_daily": schedule.next_daily.isoformat() if schedule else None,
        "next_weekly": schedule.next_weekly.isoformat() if schedule else None,
        "automatic_daily_succeeded": any(
            p["kind"] == "daily" and p["automatic"] and p["status"] == "succeeded" for p in periods
        ),
        "automatic_weekly_succeeded": any(
            p["kind"] == "weekly" and p["automatic"] and p["status"] == "succeeded" for p in periods
        ),
    }


@router.get("/api/admin/operations/observation")
def get_observation(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return observation(db)
