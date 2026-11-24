"""Check that release evidence cannot mistake manual work or stale records for readiness."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def snapshot(at, periods):
    return {"checked_at": at.isoformat(), "checks": [], "observation": {"periods": periods}}


def test_manual_weekly_and_future_schedule_are_not_completed_cycle():
    audit = load("runtime_audit")
    now = datetime(2026, 11, 5, tzinfo=timezone.utc)
    data = snapshot(
        now, [{"kind": "weekly", "edition": "scheduled", "automatic": False, "status": "succeeded"}]
    )
    data["observation"]["next_weekly"] = "2026-11-06T09:00:00+00:00"
    result = audit.assess(data, [], now)
    assert not result["automatic_weekly_processed"]
    assert not result["seven_day_records_complete"]
    assert result["next_weekly_beijing"] == "2026-11-06T17:00:00+08:00"


def test_empty_weekly_is_processed_but_not_content_generated():
    audit = load("runtime_audit")
    now = datetime.now(timezone.utc)
    data = snapshot(now, [{"kind": "weekly", "edition": "scheduled", "automatic": True, "status": "empty"}])
    result = audit.assess(data, [], now)
    assert result["automatic_weekly_processed"]
    assert not result["automatic_weekly_content_generated"]


def test_history_gaps_and_stale_monitor_cannot_pass_weekly_observation():
    audit = load("runtime_audit")
    now = datetime.now(timezone.utc)
    history = [snapshot(now - timedelta(hours=i), []) for i in range(169)]
    assert audit.assess(snapshot(now, []), history, now)["seven_day_records_complete"]
    assert not audit.assess(snapshot(now, []), history[::4], now)["seven_day_records_complete"]
    assert not audit.assess(snapshot(now - timedelta(minutes=4), []), history, now)[
        "seven_day_records_complete"
    ]


def test_reader_delivery_observes_the_same_public_version_and_all_ten_weekdays(tmp_path):
    import httpx
    study = load("observe_reader_delivery")
    days = study.study_days()
    assert (len(days), str(days[0]), str(days[-1])) == (10, "2026-11-25", "2026-12-08")
    assert all(day.weekday() < 5 for day in days)
    issue = {"id": "morning", "version": 1, "result": "published"}
    edition = {**issue, "edition": "scheduled", "window_end": "2026-11-25T00:30:00Z"}
    def response(req):
        if req.url.path == "/api/digests":
            return httpx.Response(200, json={"items": [edition]})
        return httpx.Response(200, json={**issue, "version": 2, "content": {"themes": [{}]}})
    with httpx.Client(base_url=study.PUBLIC_ORIGIN, transport=httpx.MockTransport(response)) as client:
        result = study.public_result(client, issue)
        assert result["morning_is_latest"] and not result["morning_detail_readable"]
    sample = tmp_path / "observation.json"
    study.save_once(sample, result)
    study.save_once(sample, {"later": True})
    assert "later" not in sample.read_text()
    study.save_once(tmp_path / "2026-11-25-morning.json", {
        "checked_at": "2026-11-25T08:45:01+08:00", "on_time": True, "phase": "morning",
        "morning": {"result": "published", "publication_mode": "automatic"},
        "public_api": {"morning_is_latest": True, "morning_detail_readable": False},
    })
    summary = study.summarize(tmp_path, datetime(2026, 11, 26, 8, 46, tzinfo=study.TZ))
    assert summary["scheduled_morning_samples"] == 1
    assert summary["automatic_and_visible_at_morning_check"] == 0
    assert summary["missing_samples"] == ["2026-11-25-evening.json", "2026-11-26-morning.json"]


def test_release_manifest_rejects_missing_parent_or_split_heads(tmp_path):
    manifest = load("release_manifest")
    (tmp_path / "a.py").write_text('revision = "a"\ndown_revision = None\n')
    (tmp_path / "b.py").write_text('revision = "b"\ndown_revision = "a"\n')
    assert manifest.migration_heads(tmp_path) == ["b"]
    (tmp_path / "c.py").write_text('revision = "c"\ndown_revision = "a"\n')
    with pytest.raises(ValueError, match="exactly one"):
        manifest.migration_heads(tmp_path)
    (tmp_path / "c.py").write_text('revision = "c"\ndown_revision = "missing"\n')
    with pytest.raises(ValueError, match="parents missing"):
        manifest.migration_heads(tmp_path)
