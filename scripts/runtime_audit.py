"""Assess existing monitor evidence; never generate, publish, or send content."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/operations"
TZ = ZoneInfo("Asia/Shanghai")


def at(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("Observation times must include a timezone")
    return parsed


def assess(snapshot, history, checked_at=None):
    current = checked_at or datetime.now(timezone.utc)
    observed = snapshot.get("observation") or {}
    recorded = at(snapshot["checked_at"])
    fresh = timedelta(0) <= current - recorded <= timedelta(minutes=3)
    times = sorted(
        {at(s["checked_at"]) for s in history if "checked_at" in s} | {recorded}
    )
    past = [t for t in times if t <= current]
    first = past[0] if past else recorded
    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(past, past[1:])]
    if past:
        gaps.append((current - past[-1]).total_seconds() / 3600)
    periods = [
        p
        for p in observed.get("periods", [])
        if p.get("automatic") and p.get("edition") == "scheduled"
    ]
    terminal = {"succeeded", "empty"}
    weekly = [p for p in periods if p["kind"] == "weekly"]
    daily = [p for p in periods if p["kind"] == "daily"]
    issues = [c for c in snapshot.get("checks", []) if c["status"] != "ok"]
    return {
        "checked_at": current.isoformat(),
        "monitor_checked_at": recorded.isoformat(),
        "monitor_fresh": fresh,
        "observed_from": first.isoformat(),
        "hourly_snapshots": len(past),
        "observed_hours": round(max(0, (current - first).total_seconds() / 3600), 2),
        "largest_record_gap_hours": round(max(gaps, default=0), 2),
        "seven_day_records_complete": fresh
        and current - first >= timedelta(days=7)
        and max(gaps, default=0) <= 2,
        "automatic_daily_processed": any(p["status"] in terminal for p in daily),
        "automatic_weekly_processed": any(p["status"] in terminal for p in weekly),
        "automatic_weekly_content_generated": any(
            p["status"] == "succeeded" for p in weekly
        ),
        "automatic_daily_published": any(p.get("published_automatically") for p in daily),
        "automatic_weekly_published": any(p.get("published_automatically") for p in weekly),
        "notification_readiness": observed.get("notification_readiness"),
        "daily_periods": daily,
        "weekly_periods": weekly,
        "next_daily_beijing": at(observed["next_daily"]).astimezone(TZ).isoformat()
        if observed.get("next_daily")
        else None,
        "next_weekly_beijing": at(observed["next_weekly"]).astimezone(TZ).isoformat()
        if observed.get("next_weekly")
        else None,
        "collection": observed.get("collection", {}),
        "collection_links_discovered": observed.get("collection_links_discovered"),
        "duplicate_links_skipped": observed.get("duplicate_links_skipped"),
        "collected_items": observed.get("collected_items", {}),
        "tasks": snapshot.get("tasks", []),
        "sources": snapshot.get("sources", []),
        "attention": issues,
        "physical_phone_verified": False,
        "scope": "Recorded backend operations only; empty periods are not generated reports; future schedules are not completed runs",
    }


def write_report(snapshot, directory=BASE):
    history = []
    for path in (directory / "history").glob("????????T??.json"):
        try:
            history.append(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
    result = assess(snapshot, history)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "readiness.json"
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    pending.replace(path)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    result = write_report(json.loads((BASE / "latest.json").read_text()))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
