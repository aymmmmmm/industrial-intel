"""Record the public reading result at the scheduled time without generating or sending anything."""

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import collection_selection, digests  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    AuditEntry,
    CollectionBudget,
    CollectionItem,
    DigestIssue,
    DigestSchedule,
    DigestTask,
    DigestVersion,
)

TZ = ZoneInfo("Asia/Shanghai")
START, END = date(2026, 11, 25), date(2026, 12, 8)
PUBLIC_ORIGIN = "https://api.msg4anym.cn"


def study_days():
    return [
        START + timedelta(days=i)
        for i in range((END - START).days + 1)
        if (START + timedelta(days=i)).weekday() < 5
    ]


def records(db, at):
    day = at.astimezone(TZ).date()
    start = datetime.combine(day, time(), TZ)
    schedule = db.get(DigestSchedule, "team")
    config = (
        digests.ScheduleConfig.model_validate(schedule.config)
        if schedule
        else digests.ScheduleConfig()
    )
    cutoff = digests.cutoff(day, "daily", config)
    issue = db.scalar(
        select(DigestIssue).where(
            DigestIssue.kind == "daily",
            DigestIssue.edition == "scheduled",
            DigestIssue.window_end == cutoff,
        )
    )
    morning = {
        "cutoff": cutoff.isoformat(),
        "id": None,
        "task": None,
        "result": "missing",
    }
    if issue:
        task = digests.latest_task(db, issue)
        version = db.scalar(
            select(DigestVersion).where(
                DigestVersion.issue_id == issue.id,
                DigestVersion.number == issue.published_version,
            )
        )
        entry = (
            db.scalar(
                select(AuditEntry)
                .where(
                    AuditEntry.action == "digest.publish",
                    AuditEntry.target_id == issue.id,
                    AuditEntry.created_at <= at,
                    AuditEntry.details["version"].as_integer()
                    == issue.published_version,
                )
                .order_by(AuditEntry.created_at.desc())
                .limit(1)
            )
            if version
            else None
        )
        morning.update(
            id=issue.id,
            task=task.status if task else None,
            result=issue.status,
            version=issue.published_version,
            edition=issue.edition,
            publication_mode=entry.details.get("review_mode", "manual")
            if entry
            else None,
            published_at=entry.created_at.isoformat() if entry else None,
        )
        if task and task.status == "empty" and not version:
            morning["result"] = "empty"
    event_ids = set()
    editions = []
    for iid, edition, published, content, snapshot in db.execute(
        select(
            DigestIssue.id,
            DigestIssue.edition,
            DigestIssue.first_published_at,
            DigestVersion.content,
            DigestTask.source_snapshot,
        )
        .join(
            DigestVersion,
            (DigestVersion.issue_id == DigestIssue.id)
            & (DigestVersion.number == DigestIssue.published_version),
        )
        .join(DigestTask, DigestTask.id == DigestVersion.task_id)
        .where(
            DigestIssue.kind == "daily",
            DigestIssue.status == "published",
            DigestIssue.first_published_at <= at,
        )
        .order_by(DigestIssue.first_published_at, DigestIssue.id)
    ):
        included = {key for theme in content["themes"] for key in theme["article_ids"]}
        events = {a["event_id"] for a in snapshot["articles"] if a["id"] in included}
        if published >= start:
            ages = [
                (
                    published.astimezone(TZ).date()
                    - date.fromisoformat(a["content"]["source_date"])
                ).days
                for a in snapshot["articles"]
                if a["id"] in included and a["content"].get("source_date")
            ]
            editions.append(
                {
                    "id": iid,
                    "edition": edition,
                    "events": len(events),
                    "original_to_digest_days": ages,
                    "previously_published_events": sorted(events & event_ids),
                }
            )
        event_ids.update(events)
    history = collection_selection.selection_history(db, at)
    waiting = {
        c.event: c
        for c in collection_selection.available(db, at)
        if all(key not in history.event_owners for key in c.event_keys)
    }
    reserved = db.get(CollectionBudget, day)
    expired = db.scalar(
        select(func.count())
        .select_from(CollectionItem)
        .where(
            CollectionItem.import_id.is_not(None),
            CollectionItem.status == "skipped",
            CollectionItem.reason == "原文日期早于近期采集窗口",
            CollectionItem.updated_at.between(start, at),
        )
    )
    return {
        "morning": morning,
        "editions_published_today": editions,
        "generation": {
            "reserved": reserved.reserved if reserved else 0,
            "categories": dict(history.by_category),
            "publishers": dict(history.by_publisher),
            "waiting_by_relevance": dict(
                Counter(c.relevance for c in waiting.values())
            ),
            "expiring_within_two_days": sum(
                (c.published - day).days + c.lookback <= 2 for c in waiting.values()
            ),
            "expired_after_import_today": expired,
        },
    }


def public_result(client, morning):
    result = {
        "latest": None,
        "latest_detail_readable": False,
        "morning_is_latest": False,
        "morning_detail_readable": False,
    }
    try:
        listing = client.get(
            "/api/digests", params={"kind": "daily", "compact": "true", "limit": 1}
        )
        listing.raise_for_status()
        items = listing.json()["items"]
        if items:
            latest = items[0]
            result["latest"] = {
                k: latest[k] for k in ("id", "version", "edition", "window_end")
            }
            detail = client.get("/api/digests/" + latest["id"])
            detail.raise_for_status()
            body = detail.json()
            result["latest_detail_readable"] = (
                body["id"] == latest["id"]
                and body["version"] == latest["version"]
                and bool(body["content"]["themes"])
            )
            result["morning_is_latest"] = latest["id"] == morning["id"] and latest[
                "version"
            ] == morning.get("version")
            if result["morning_is_latest"]:
                result["morning_detail_readable"] = result["latest_detail_readable"]
        if (
            morning["id"]
            and morning["result"] == "published"
            and not result["morning_is_latest"]
        ):
            detail = client.get("/api/digests/" + morning["id"])
            detail.raise_for_status()
            body = detail.json()
            result["morning_detail_readable"] = (
                body["id"] == morning["id"]
                and body["version"] == morning["version"]
                and bool(body["content"]["themes"])
            )
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        result["error"] = type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError):
            result["http_status"] = exc.response.status_code
    return result


def save_once(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                pass
        finally:
            temp.unlink(missing_ok=True)


def summarize(directory, at):
    rows = []
    missing = []
    for day in study_days():
        for phase, clock in (("morning", time(8, 45)), ("evening", time(20, 5))):
            if datetime.combine(day, clock, TZ) > at:
                continue
            file = directory / f"{day}-{phase}.json"
            if not file.exists():
                missing.append(file.name)
                continue
            row = json.loads(file.read_text())
            morning = row.get("morning", {})
            public = row.get("public_api", {})
            selection = row.get("selection_comparison", {})
            rows.append(
                {
                    "day": str(day),
                    "phase": phase,
                    "checked_at": row["checked_at"],
                    "on_time": row["on_time"],
                    "issue_status": morning.get("result"),
                    "publication_mode": morning.get("publication_mode"),
                    "today_shows_scheduled_version": public.get("morning_is_latest")
                    and public.get("morning_detail_readable"),
                    "latest_detail_readable": public.get("latest_detail_readable"),
                    "errors": [
                        x
                        for x in (
                            row.get("observation_error"),
                            row.get("selection_error"),
                            public.get("error"),
                        )
                        if x
                    ],
                    "repeated_events": sum(
                        len(x["previously_published_events"])
                        for x in row.get("editions_published_today", [])
                    ),
                    "actual_publishers": row.get("generation", {}).get("publishers"),
                    "expired_after_import": row.get("generation", {}).get(
                        "expired_after_import_today"
                    ),
                    "selected_topics_old": selection.get("old", {}).get("topics"),
                    "selected_topics_new": selection.get("new", {}).get("topics"),
                }
            )
    mornings = [r for r in rows if r["phase"] == "morning" and r["on_time"]]
    return {
        "checked_at": at.isoformat(),
        "planned_days": len(study_days()),
        "scheduled_morning_samples": len(mornings),
        "automatic_and_visible_at_morning_check": sum(
            r["publication_mode"] == "automatic"
            and bool(r["today_shows_scheduled_version"])
            for r in mornings
        ),
        "empty_mornings": sum(r["issue_status"] == "empty" for r in mornings),
        "missing_samples": missing,
        "samples": rows,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Print a current reading without recording an observation.",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Summarize recorded observations and missed checks.",
    )
    args = parser.parse_args()
    at = datetime.now(TZ)
    phase = "morning" if at.hour < 13 else "evening"
    planned = datetime.combine(
        at.date(), time(8, 45) if phase == "morning" else time(20, 5), TZ
    )
    path = (
        ROOT
        / "data"
        / "operations"
        / "reader-delivery-20261124"
        / f"{at.date()}-{phase}.json"
    )
    if args.summary:
        print(json.dumps(summarize(path.parent, at), indent=2, ensure_ascii=False))
        return
    if not args.preview and (at.date() not in study_days() or path.exists()):
        return
    report = {
        "checked_at": at.isoformat(),
        "phase": phase,
        "on_time": timedelta() <= at - planned < timedelta(minutes=5),
    }
    try:
        with SessionLocal() as db:
            db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            )
            report.update(records(db, at))
    except Exception as exc:
        report["observation_error"] = type(exc).__name__
    with httpx.Client(base_url=PUBLIC_ORIGIN, timeout=12) as client:
        report["public_api"] = public_result(
            client, report.get("morning", {"id": None, "result": "unknown"})
        )
    if phase == "evening" and "observation_error" not in report:
        from replay_selection import replay

        try:
            with SessionLocal() as db:
                db.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                report["selection_comparison"] = replay(db, at.date())
        except Exception as exc:
            report["selection_error"] = type(exc).__name__
    if not args.preview:
        save_once(path, report)
        summary = path.parent / "summary.json"
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, delete=False
        ) as stream:
            json.dump(summarize(path.parent, at), stream, indent=2, ensure_ascii=False)
        Path(stream.name).replace(summary)
    print(json.dumps(report, ensure_ascii=False))
    if (
        report.get("observation_error")
        or report.get("selection_error")
        or report["public_api"].get("error")
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
