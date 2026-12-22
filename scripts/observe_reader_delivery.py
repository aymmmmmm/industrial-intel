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
from app import collection_selection, digests, morning_supply  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.generation import MORNING_FALLBACK_LABEL  # noqa: E402
from app.models import (  # noqa: E402
    AuditEntry,
    CollectionBudget,
    CollectionItem,
    DigestIssue,
    DigestSchedule,
    DigestTask,
    DigestVersion,
    Notification,
)

TZ = ZoneInfo("Asia/Shanghai")
START, END = date(2026, 11, 25), date(2026, 12, 8)
PUBLIC_ORIGIN = "https://api.msg4anym.cn"
SAMPLES = {
    "supply_open": (time(6, 50), timedelta(minutes=5), date(2026, 11, 27)),
    "supply_close": (time(7, 14), timedelta(minutes=1), date(2026, 11, 27)),
    "morning": (time(8, 45), timedelta(minutes=5), START),
    "evening": (time(20, 5), timedelta(minutes=5), START),
}
SUPPLY_PHASES = ("supply_open", "supply_close")


def study_days():
    return [
        START + timedelta(days=i)
        for i in range((END - START).days + 1)
        if (START + timedelta(days=i)).weekday() < 5
    ]


def daily_period(db, day):
    schedule = db.get(DigestSchedule, "team")
    config = (
        digests.ScheduleConfig.model_validate(schedule.config)
        if schedule
        else digests.ScheduleConfig()
    )
    return schedule, digests.cutoff(day, "daily", config)


def supply_snapshot(db, at):
    _, cutoff = daily_period(db, at.astimezone(TZ).date())
    return {
        "cutoff": cutoff.isoformat(),
        "supply": morning_supply.inspect_supply(db, at),
    }


def notification_records(db, editions):
    items = {}
    ids = [edition["id"] for edition in editions]
    if ids:
        for target_id, version, status, count, attempts in db.execute(
            select(
                Notification.target_id,
                Notification.target_version,
                Notification.status,
                func.count(),
                func.sum(Notification.attempts),
            )
            .where(Notification.kind == "daily", Notification.target_id.in_(ids))
            .group_by(Notification.target_id, Notification.target_version, Notification.status)
            .order_by(Notification.target_id, Notification.target_version, Notification.status)
        ):
            items.setdefault(target_id, []).append(
                {"version": version, "status": status, "count": count, "attempts": attempts}
            )
    return items


def records(db, at):
    day = at.astimezone(TZ).date()
    start = datetime.combine(day, time(), TZ)
    schedule, cutoff = daily_period(db, day)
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
        "schedule_enabled": bool(schedule and schedule.enabled),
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
            task_id=task.id if task else None,
            task_error_code=task.error_code if task else None,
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
            bodies = [a["content"] for a in snapshot["articles"] if a["id"] in included]
            ages = [
                (published.astimezone(TZ).date() - date.fromisoformat(body["source_date"])).days
                for body in bodies if body.get("source_date")
            ]
            editions.append(
                {
                    "id": iid,
                    "edition": edition,
                    "events": len(events),
                    "publishers": dict(Counter(body["publisher"] for body in bodies if body.get("publisher"))),
                    "marked_fallback_articles": sum(
                        body.get("basis", "").startswith(MORNING_FALLBACK_LABEL) for body in bodies
                    ),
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
        "notifications": notification_records(db, editions),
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


def public_json(client, path, result, stage, *, params=None):
    response_info = result["responses"].setdefault(stage, {})
    try:
        response = client.get(path, params=params)
        response_info.update(
            status=response.status_code,
            serving=response.headers.get("X-Intel-Serving"),
            snapshot_at=response.headers.get("X-Intel-Snapshot-At"),
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        response_info["error"] = type(exc).__name__
        result.setdefault("error", type(exc).__name__)
        result.setdefault("http_status", response_info.get("status"))
        return None
    finally:
        response_info["checked_at"] = datetime.now(TZ).isoformat()


def public_detail(client, issue, result, stage):
    body = public_json(client, "/api/digests/" + issue["id"], result, stage)
    if body is None:
        return False
    try:
        sources = {article["id"] for article in body["sources"]}
        referenced = {key for theme in body["content"]["themes"] for key in theme["article_ids"]}
        result["responses"][stage]["readable_cards"] = len(sources & referenced)
        return (
            body["id"] == issue["id"]
            and body["version"] == issue["version"]
            and bool(referenced)
            and referenced <= sources
        )
    except (KeyError, TypeError) as exc:
        result["responses"][stage]["error"] = type(exc).__name__
        result.setdefault("error", type(exc).__name__)
        return False


def public_result(client, morning):
    result = {
        "latest": None,
        "latest_detail_readable": False,
        "morning_is_latest": False,
        "morning_detail_readable": False,
        "responses": {},
    }
    listing = public_json(
        client, "/api/digests", result, "listing",
        params={"kind": "daily", "compact": "true", "limit": 1},
    )
    if listing is not None:
        try:
            if items := listing["items"]:
                latest = {k: items[0][k] for k in ("id", "version", "edition", "window_end")}
                result["latest"] = latest
                result["morning_is_latest"] = (
                    latest["id"] == morning["id"] and latest["version"] == morning.get("version")
                )
        except (KeyError, TypeError, IndexError) as exc:
            result["responses"]["listing"]["error"] = result["error"] = type(exc).__name__
    if latest := result["latest"]:
        result["latest_detail_readable"] = public_detail(client, latest, result, "latest_detail")
    if result["morning_is_latest"]:
        result["morning_detail_readable"] = result["latest_detail_readable"]
    elif morning["id"] and morning["result"] == "published":
        result["morning_detail_readable"] = public_detail(client, morning, result, "morning_detail")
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


def phase_at(at):
    return next(
        (phase for phase in reversed(SAMPLES) if at.time() >= SAMPLES[phase][0]),
        None,
    )


def delivery_state(report):
    morning = report.get("morning", {})
    public = report.get("public_api", {})
    if report.get("observation_error"):
        return "source_observation_failed"
    if public.get("responses", {}).get("listing", {}).get("error"):
        return "public_listing_failed"
    if public.get("morning_is_latest") and public.get("morning_detail_readable"):
        return "scheduled_visible"
    latest = public.get("latest") or {}
    if latest.get("edition") == "interim" and public.get("latest_detail_readable"):
        end = datetime.fromisoformat(latest["window_end"].replace("Z", "+00:00"))
        checked = datetime.fromisoformat(report["checked_at"])
        if end.astimezone(TZ).date() == checked.astimezone(TZ).date():
            return "today_interim_visible"
    if public.get("morning_detail_readable"):
        return "scheduled_readable_off_home"
    if morning.get("result") == "published":
        return "scheduled_published_not_visible"
    if morning.get("schedule_enabled") is False:
        return "schedule_disabled"
    cutoff = morning.get("cutoff")
    if cutoff and datetime.fromisoformat(report["checked_at"]) < datetime.fromisoformat(cutoff):
        return "scheduled_not_due"
    if morning.get("result") == "empty":
        return "scheduled_empty"
    if morning.get("task") == "failed":
        return "scheduled_task_failed"
    if morning.get("id"):
        return "scheduled_unpublished"
    return "scheduled_missing"


def matching_supply(snapshot, cutoff):
    if snapshot.get("on_time") and snapshot.get("cutoff") == cutoff:
        decision = snapshot.get("supply")
        if decision and decision["status"] != "outside_window":
            return decision
    return None


def summarize(directory, at):
    rows = []
    missing = []
    supply_days = []
    for day in study_days():
        snapshots = {}
        for phase, (clock, _, first_day) in SAMPLES.items():
            if day < first_day or datetime.combine(day, clock, TZ) > at:
                continue
            file = directory / f"{day}-{phase}.json"
            if not file.exists():
                missing.append(file.name)
                continue
            row = json.loads(file.read_text())
            snapshots[phase] = row
            if phase in SUPPLY_PHASES:
                continue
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
                    "delivery_state": delivery_state(row),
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
        if any(phase in snapshots for phase in SUPPLY_PHASES) or (
            day >= SAMPLES["supply_open"][2] and "morning" in snapshots
        ):
            reader = snapshots.get("morning", {})
            morning = reader.get("morning", {})
            cutoff = morning.get("cutoff") or next(
                (snapshots[phase].get("cutoff") for phase in SUPPLY_PHASES if phase in snapshots),
                None,
            )
            supply_days.append(
                {
                    "day": day.isoformat(),
                    "cutoff": cutoff,
                    "issue_id": morning.get("id"),
                    "early": matching_supply(snapshots.get("supply_open", {}), cutoff),
                    "before_close": matching_supply(snapshots.get("supply_close", {}), cutoff),
                    "observations": {
                        phase: {
                            key: snapshots[phase].get(key)
                            for key in ("checked_at", "cutoff", "on_time", "observation_error")
                        }
                        for phase in SUPPLY_PHASES if phase in snapshots
                    },
                    "morning_delivery": delivery_state(reader) if reader else None,
                    "evening_delivery": (
                        delivery_state(snapshots["evening"]) if "evening" in snapshots else None
                    ),
                    "notifications": {
                        phase: snapshots[phase].get("notifications")
                        for phase in ("morning", "evening") if phase in snapshots
                    },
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
        "morning_supply_days": supply_days,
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
    directory = ROOT / "data" / "operations" / "reader-delivery-20261124"
    if args.summary:
        print(json.dumps(summarize(directory, at), indent=2, ensure_ascii=False))
        return
    phase = phase_at(at)
    if args.preview and phase not in SUPPLY_PHASES:
        phase = "morning" if at.hour < 13 else "evening"
    if phase is None:
        return
    clock, grace, first_day = SAMPLES[phase]
    planned = datetime.combine(at.date(), clock, TZ)
    on_time = timedelta() <= at - planned < grace
    if args.preview and phase in SUPPLY_PHASES and not on_time:
        phase, on_time = "morning", False
    path = directory / f"{at.date()}-{phase}.json"
    if not args.preview and (
        not on_time or at.date() < first_day or at.date() not in study_days() or path.exists()
    ):
        return
    report = {
        "checked_at": at.isoformat(),
        "phase": phase,
        "on_time": on_time,
    }
    try:
        with SessionLocal() as db:
            db.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            )
            reader = supply_snapshot if phase in SUPPLY_PHASES else records
            report.update(reader(db, at))
    except Exception as exc:
        report["observation_error"] = type(exc).__name__
    if phase not in SUPPLY_PHASES:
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
        or report.get("public_api", {}).get("error")
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
