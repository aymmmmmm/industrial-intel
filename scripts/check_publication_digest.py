"""Read actual scheduled publication and digest records for a Beijing calendar day."""

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from sqlalchemy import select  # noqa: E402
from app import digests  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Article, AuditEntry, DigestIssue, DigestSchedule, DigestTask, now  # noqa: E402
from app.workdays import is_workday  # noqa: E402


def report(db, day):
    tz = ZoneInfo("Asia/Shanghai")
    start = datetime.combine(day, time(), tz)
    end = start + timedelta(days=1)
    schedule = db.get(DigestSchedule, "team")
    config = (
        digests.ScheduleConfig.model_validate(schedule.config)
        if schedule
        else digests.ScheduleConfig()
    )
    cutoff = digests.cutoff(day, "daily", config)
    result = {
        "day": str(day),
        "timezone": "Asia/Shanghai",
        "checked_at": now().isoformat(),
        "cutoff": cutoff.isoformat(),
        "status": "pending",
        "errors": [],
    }
    if now() < cutoff:
        result["reason"] = "尚未到日报截止时间，不能判断定时执行结果"
        return result
    if not is_workday(day) and not config.daily_weekends:
        result["reason"] = "本日不安排工作日日报"
        return result
    articles = list(
        db.scalars(
            select(Article).where(
                Article.first_published_at >= start, Article.first_published_at < end
            )
        )
    )
    events = list(
        db.scalars(
            select(AuditEntry).where(
                AuditEntry.action == "article.scheduled_publish",
                AuditEntry.created_at >= start,
                AuditEntry.created_at < end,
            )
        )
    )
    result["articles_published_today"] = [
        {"id": a.id, "title": a.title, "at": a.first_published_at.isoformat()}
        for a in articles
    ]
    result["automatic_publications"] = [
        e.target_id for e in events if e.details.get("manual") is False
    ]
    if len(articles) > 3:
        result["errors"].append("今日发布文章超过3篇")
    issue = db.scalar(
        select(DigestIssue).where(
            DigestIssue.kind == "daily",
            DigestIssue.edition == "scheduled",
            DigestIssue.window_end == cutoff,
        )
    )
    result["scheduled_digest"] = (
        {"id": issue.id, "status": issue.status} if issue else None
    )
    stages = db.scalars(
        select(DigestIssue)
        .where(
            DigestIssue.kind == "daily",
            DigestIssue.edition == "interim",
            DigestIssue.window_end > cutoff,
            DigestIssue.window_end < end,
        )
        .order_by(DigestIssue.window_end.desc())
    )
    for stage in stages:
        marker = db.scalar(
            select(AuditEntry).where(
                AuditEntry.action == "digest.catchup_created",
                AuditEntry.details["issue_id"].as_string() == stage.id,
            )
        )
        if marker:
            issue = stage
            break
    if not issue:
        result["status"], result["reason"] = "missing", "到期后尚无定时日报记录"
        return result
    task = db.scalar(
        select(DigestTask)
        .where(DigestTask.issue_id == issue.id)
        .order_by(DigestTask.created_at.desc())
    )
    result["digest"] = {
        "id": issue.id,
        "edition": issue.edition,
        "status": issue.status,
        "task_status": task.status if task else None,
        "automatic": bool(task and task.automatic),
        "error": task.error if task else None,
    }
    if task:
        expected = digests.select_snapshot(
            db, "daily", issue.window_start, issue.window_end
        )
        ids = [a["id"] for a in task.source_snapshot["articles"]]
        is_card_edition = task.prompt_version == digests.DAILY_CARDS_VERSION
        previous_events = digests.published_daily_events(db, issue, as_of=task.created_at) if is_card_edition else set()
        expected_ids = {a["id"] for a in expected["articles"] if a.get("event_id") not in previous_events}
        result["source_article_ids"] = ids
        result["excluded"] = task.source_snapshot.get("excluded", []) if is_card_edition else expected["excluded"]
        if len(ids) != len(set(ids)):
            result["errors"].append("日报来源有重复文章")
        if set(ids) != expected_ids:
            result["errors"].append(
                "日报来源与当前可核对的窗口内审核发布文章不一致；需检查后续撤回和版本记录"
            )
    publish_event = db.scalar(
        select(AuditEntry).where(
            AuditEntry.action == "digest.publish",
            AuditEntry.target_id == issue.id,
            AuditEntry.details["review_mode"].as_string() == "automatic",
            AuditEntry.details["version"].as_integer() == issue.published_version,
        )
    )
    result["digest_automatically_published"] = bool(
        issue.status == "published" and publish_event
    )
    result["status"] = (
        "passed"
        if task
        and task.automatic
        and task.status == "succeeded"
        and (bool(result["automatic_publications"]) or task.prompt_version == digests.DAILY_CARDS_VERSION)
        and result["digest_automatically_published"]
        and not result["errors"]
        else "needs_review"
    )
    if task and task.automatic and task.status == "empty" and not ids and not expected_ids and not result["errors"]:
        result["status"] = "empty"
    result["publication_verified"] = bool(result["automatic_publications"])
    result["digest_published"] = issue.status == "published"
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with SessionLocal() as db:
        value = report(db, args.day)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(value, ensure_ascii=False, indent=2))
    print(json.dumps(value, ensure_ascii=False))
    return 0 if value["status"] in {"passed", "pending", "empty"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
