import importlib.util
import json
import sys
from contextlib import nullcontext
from datetime import date, datetime, time
from pathlib import Path

import httpx
import pytest


spec = importlib.util.spec_from_file_location(
    "observe_reader_delivery",
    Path(__file__).resolve().parents[2] / "scripts" / "observe_reader_delivery.py",
)
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)

DAY = date(2026, 11, 27)


def local(hour, minute):
    return datetime.combine(DAY, time(hour, minute), observer.TZ)


def result_for(listing, details, target=None):
    def respond(request):
        if request.url.path == "/api/digests":
            assert dict(request.url.params) == {"kind": "daily", "compact": "true", "limit": "1"}
            response = listing
        else:
            response = details[request.url.path.rsplit("/", 1)[-1]]
        return httpx.Response(
            response if isinstance(response, int) else 200,
            json=response if isinstance(response, dict) else None,
            headers={"X-Intel-Serving": "cloud-replica", "X-Intel-Snapshot-At": "1000"},
        )

    with httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(respond)) as client:
        return observer.public_result(client, target or {"id": "due", "version": 2, "result": "published"})


def issue(id, version=2, edition="scheduled", end=None):
    return {"id": id, "version": version, "edition": edition, "window_end": end or local(8, 30).isoformat()}


def detail(id, version=2, sources=("article",)):
    return {
        "id": id,
        "version": version,
        "content": {"themes": [{"article_ids": ["article"]}]},
        "sources": [{"id": source} for source in sources],
    }


def test_public_checks_home_separately_from_scheduled_detail():
    public = result_for({"items": [issue("old")]}, {"old": 503, "due": detail("due")})
    assert public["morning_detail_readable"]
    assert not public["morning_is_latest"]
    assert public["responses"]["latest_detail"]["status"] == 503
    assert public["responses"]["morning_detail"]["serving"] == "cloud-replica"
    assert public["responses"]["morning_detail"]["snapshot_at"] == "1000"


def test_visible_title_with_missing_article_cards_is_not_readable():
    public = result_for({"items": [issue("due")]}, {"due": detail("due", sources=())})
    assert public["morning_is_latest"]
    assert not public["morning_detail_readable"]
    assert public["responses"]["latest_detail"]["readable_cards"] == 0


@pytest.mark.parametrize(
    ("listing", "details", "morning", "expected"),
    [
        (
            {"items": [issue("due")]},
            {"due": detail("due")},
            {"id": "due", "version": 2, "result": "published"},
            "scheduled_visible",
        ),
        (
            {"items": [issue("due", 1)]},
            {"due": detail("due", 1)},
            {"id": "due", "version": 2, "result": "published"},
            "scheduled_published_not_visible",
        ),
        (
            {"items": [issue("extra", edition="interim", end=local(8, 42).isoformat())]},
            {"extra": detail("extra")},
            {"id": "due", "result": "empty"},
            "today_interim_visible",
        ),
        (
            503,
            {"due": detail("due")},
            {"id": "due", "version": 2, "result": "published"},
            "public_listing_failed",
        ),
        ({"items": []}, {}, {"id": "due", "result": "draft", "task": "failed"}, "scheduled_task_failed"),
        (
            {"items": []},
            {},
            {"id": None, "result": "missing", "schedule_enabled": False},
            "schedule_disabled",
        ),
        (
            {"items": []},
            {},
            {"id": None, "result": "missing", "schedule_enabled": True, "cutoff": local(9, 0).isoformat()},
            "scheduled_not_due",
        ),
    ],
)
def test_delivery_distinguishes_pipeline_and_visibility(listing, details, morning, expected):
    public = result_for(listing, details, morning)
    row = {"public_api": public, "morning": morning, "checked_at": local(8, 45).isoformat()}
    assert observer.delivery_state(row) == expected


def test_summary_links_only_on_time_samples_of_the_same_issue(tmp_path):
    cutoff = local(8, 30).isoformat()
    early = {
        "checked_at": local(6, 50).isoformat(),
        "on_time": True,
        "cutoff": cutoff,
        "supply": {"status": "waiting", "stage": "import"},
    }
    close = {
        "checked_at": local(7, 14).isoformat(),
        "on_time": True,
        "cutoff": local(8, 50).isoformat(),
        "supply": {"status": "no_candidate"},
    }
    reader = {
        "checked_at": local(8, 45).isoformat(),
        "on_time": True,
        "morning": {"cutoff": cutoff, "result": "empty"},
        "public_api": {},
    }
    for phase, row in (("supply_open", early), ("supply_close", close), ("morning", reader)):
        assert observer.phase_at(datetime.fromisoformat(row["checked_at"])) == phase
        observer.save_once(tmp_path / f"{DAY}-{phase}.json", row)
    observer.save_once(tmp_path / f"{DAY}-morning.json", {"new": "data"})
    assert json.loads((tmp_path / f"{DAY}-morning.json").read_text()) == reader
    summary = observer.summarize(tmp_path, local(8, 46))
    day = summary["morning_supply_days"][0]
    assert day["early"] == early["supply"]
    assert day["before_close"] is None
    assert day["observations"]["supply_close"]["cutoff"] == close["cutoff"]
    assert day["morning_delivery"] == "scheduled_empty"
    assert summary["scheduled_morning_samples"] == 1
    assert all("supply_" not in file for file in summary["missing_samples"])


def test_early_timer_runs_save_separately_using_only_read_only_database(monkeypatch, tmp_path):
    class Clock(datetime):
        current = local(6, 50)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    class Session:
        def execute(self, statement):
            assert str(statement) == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"

    def inspect(db, at):
        assert isinstance(db, Session)
        return {"cutoff": local(8, 30).isoformat(), "supply": {"status": "waiting"}}

    def unexpected_network(**kwargs):
        pytest.fail("Early observation must not request the public API")

    monkeypatch.setattr(observer, "datetime", Clock)
    monkeypatch.setattr(observer, "ROOT", tmp_path)
    monkeypatch.setattr(observer, "SessionLocal", lambda: nullcontext(Session()))
    monkeypatch.setattr(observer, "supply_snapshot", inspect)
    monkeypatch.setattr(observer.httpx, "Client", unexpected_network)
    monkeypatch.setattr(sys, "argv", ["observe_reader_delivery.py"])
    observer.main()
    Clock.current = local(7, 14)
    observer.main()
    directory = tmp_path / "data" / "operations" / "reader-delivery-20261124"
    assert {path.name for path in directory.glob(f"{DAY}-*.json")} == {
        f"{DAY}-supply_open.json",
        f"{DAY}-supply_close.json",
    }
