import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app import automatic_publication, digest_worker, digests, models, morning_supply, notifications, worker
from app.config import settings
from app.generation import MORNING_FALLBACK_LABEL
from app.models import DigestIssue, DigestSchedule, Notification, NotificationGrant, PublicationPolicy
from conftest import full_content, sign_in
from test_digests import output as digest_output
from test_morning_supply import AT, candidate, seed

THURSDAY_CUTOFF = datetime(2026, 11, 26, 8, 30, tzinfo=digests.TZ)
FRIDAY_CUTOFF = THURSDAY_CUTOFF + timedelta(days=1)
ADJACENT_AT = THURSDAY_CUTOFF + timedelta(minutes=90)
DIRECT_AT = THURSDAY_CUTOFF + timedelta(hours=5, minutes=30)
EVENING = THURSDAY_CUTOFF.replace(hour=20, minute=0)


@pytest.fixture
def timeline(parsed, monkeypatch):
    class Clock(datetime):
        current = THURSDAY_CUTOFF + timedelta(minutes=15)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

    client, sessions, ids, _, evidence = parsed
    monkeypatch.setattr(models, "datetime", Clock)
    monkeypatch.setattr(settings, "session_hours", 72)
    monkeypatch.setattr(settings, "collection_enabled", True)
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(settings, "digest_daily_automatic_limit", 2)
    monkeypatch.setattr(digest_worker, "dispatch", lambda _: True)
    sign_in(client)
    config = digests.ScheduleConfig()
    with sessions() as db:
        db.add(
            DigestSchedule(
                id="team",
                enabled=True,
                config=config.model_dump(),
                requested_by=ids["admin"],
                next_daily=THURSDAY_CUTOFF,
                next_weekly=digests.next_cutoff(THURSDAY_CUTOFF, "weekly", config),
            )
        )
        db.add(
            PublicationPolicy(
                id="team",
                enabled=True,
                automatic_enabled=True,
                automatic_start_at=THURSDAY_CUTOFF - timedelta(days=1),
            )
        )
        db.commit()
    digest_worker.digest_tick.run()
    return SimpleNamespace(client=client, sessions=sessions, ids=ids, evidence_id=evidence["id"], clock=Clock)


def publish_article(timeline, at, *, adjacent):
    timeline.clock.current = at
    body = full_content(timeline.evidence_id)
    body["source_date"] = at.date().isoformat()
    if adjacent:
        body.update(
            title="设备诊断应用案例", category="application", basis=MORNING_FALLBACK_LABEL + body["basis"]
        )
    body["insight"]["blocks"][0]["evidence_ids"] = [timeline.evidence_id]
    draft = (
        timeline.client.post(
            "/api/admin/articles",
            json={"event_key": "adjacent-event" if adjacent else "direct-event", "content": body},
        )
        .raise_for_status()
        .json()
    )
    return (
        timeline.client.post(
            f"/api/admin/articles/{draft['id']}/publish",
            json={"expected_revision": draft["revision"], "evidence_reviewed": True},
        )
        .raise_for_status()
        .json()["id"]
    )


def run_digest_cycle(timeline, at):
    timeline.clock.current = at
    digest_worker.digest_tick.run()
    with timeline.sessions() as db:
        published = automatic_publication.publish_digests(db, at)
        db.commit()
        return published


def latest_daily_cards(client):
    return client.get("/api/digests?kind=daily&compact=true&limit=1").raise_for_status().json()["items"]


def report_article_ids(client, issue_id):
    report = client.get(f"/api/digests/{issue_id}").raise_for_status().json()
    return [article_id for theme in report["content"]["themes"] for article_id in theme["article_ids"]]


@pytest.mark.parametrize("adjacent_first", [True, False], ids=["early-adjacent", "no-early-adjacent"])
def test_fallback_waits_until_direct_article_can_join_same_day_interim(timeline, adjacent_first):
    with timeline.sessions() as db:
        morning = db.scalar(select(DigestIssue).where(DigestIssue.window_end == THURSDAY_CUTOFF))
        assert morning.status == "empty"
    assert latest_daily_cards(timeline.client) == []

    if adjacent_first:
        adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
        assert run_digest_cycle(timeline, ADJACENT_AT + timedelta(minutes=5)) == []
        with timeline.sessions() as db:
            assert db.scalar(select(DigestIssue).where(DigestIssue.edition == "interim")) is None

    direct_id = publish_article(timeline, DIRECT_AT, adjacent=False)
    (interim_id,) = run_digest_cycle(timeline, DIRECT_AT + timedelta(minutes=5))
    assert latest_daily_cards(timeline.client)[0]["edition"] == "interim"
    expected = {adjacent_id, direct_id} if adjacent_first else {direct_id}
    assert set(report_article_ids(timeline.client, interim_id)) == expected
    assert run_digest_cycle(timeline, FRIDAY_CUTOFF + timedelta(minutes=15)) == []


def authorize(client, kind="daily"):
    sign_in(client, "reader")
    grant = client.post("/api/reader/notifications/prepare", json={"kind": kind}).raise_for_status().json()
    client.post(
        f"/api/reader/notifications/grants/{grant['id']}", json={"result": "accept"}
    ).raise_for_status()
    sign_in(client)
    return grant["id"]


@pytest.fixture
def wechat(timeline, monkeypatch):
    sent_pages = []

    def fake_wechat(request):
        match request.url.path:
            case "/sns/jscode2session":
                return httpx.Response(200, json={"openid": "test-openid"})
            case "/cgi-bin/stable_token":
                return httpx.Response(200, json={"access_token": "test-token"})
            case "/cgi-bin/message/subscribe/send":
                sent_pages.append(json.loads(request.content)["page"])
                return httpx.Response(200, json={"errcode": 0})
            case _:
                pytest.fail(f"Unexpected WeChat path: {request.url.path}")

    transport = httpx.MockTransport(fake_wechat)
    monkeypatch.setattr(
        notifications,
        "httpx",
        SimpleNamespace(
            Client=lambda **kwargs: httpx.Client(transport=transport, **kwargs), HTTPError=httpx.HTTPError
        ),
    )
    monkeypatch.setattr(notifications, "SessionLocal", timeline.sessions)
    monkeypatch.setattr(notifications, "secret", lambda: "test-secret")
    monkeypatch.setattr(
        notifications,
        "templates",
        lambda: {
            kind: {"id": f"test-{kind}-template", "fields": {"thing1": "title"}}
            for kind in ("daily", "weekly")
        },
    )
    monkeypatch.setattr(settings, "wechat_sending_enabled", True)

    client = timeline.client
    sign_in(client, "reader")
    client.put(
        "/api/reader/preferences", json={"daily": True, "major": False, "weekly": True}
    ).raise_for_status()
    client.post("/api/reader/notifications/bind", json={"code": "test-code"}).raise_for_status()
    sign_in(client)
    return sent_pages


@pytest.mark.parametrize(
    "legacy_status", [None, "queued", "blocked"], ids=["new", "old-queued", "old-blocked"]
)
def test_evening_fallback_is_readable_and_leaves_grant_for_next_scheduled_digest(
    timeline, wechat, legacy_status
):
    grant_id = authorize(timeline.client)
    adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
    assert run_digest_cycle(timeline, EVENING - timedelta(seconds=1)) == []
    (interim_id,) = run_digest_cycle(timeline, EVENING)
    assert report_article_ids(timeline.client, interim_id) == [adjacent_id]
    assert timeline.client.post(
        "/api/admin/notifications", json={"kind": "daily", "target_id": interim_id}
    ).raise_for_status().json() == {"created": 0}
    with timeline.sessions() as db:
        assert db.scalar(select(Notification)) is None
        if legacy_status:
            db.add(
                Notification(
                    member_id=timeline.ids["reader"],
                    kind="daily",
                    target_id=interim_id,
                    target_version=1,
                    title="旧阶段摘要",
                    page=f"pages/report/index?id={interim_id}",
                    status=legacy_status,
                )
            )
            db.commit()
    notifications.tick.run()
    assert wechat == []
    with timeline.sessions() as db:
        assert db.get(NotificationGrant, grant_id).status == "accepted"
        if legacy_status:
            item = db.scalar(select(Notification))
            assert (item.status, item.attempts, item.grant_id) == ("cancelled", 0, None)

    publish_article(timeline, FRIDAY_CUTOFF - timedelta(minutes=15), adjacent=False)
    (friday_id,) = run_digest_cycle(timeline, FRIDAY_CUTOFF + timedelta(minutes=15))
    notifications.tick.run()
    assert wechat == [f"pages/report/index?id={friday_id}"]
    with timeline.sessions() as db:
        item = db.scalar(select(Notification).where(Notification.target_id == friday_id))
        assert (item.status, item.attempts, item.grant_id) == ("sent", 1, grant_id)
        assert db.get(NotificationGrant, grant_id).status == "consumed"


def test_mixed_interim_still_sends_daily_notification(timeline, wechat):
    grant_id = authorize(timeline.client)
    adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
    direct_id = publish_article(timeline, DIRECT_AT, adjacent=False)
    (interim_id,) = run_digest_cycle(timeline, DIRECT_AT + timedelta(minutes=5))
    assert set(report_article_ids(timeline.client, interim_id)) == {adjacent_id, direct_id}
    notifications.tick.run()
    assert wechat == [f"pages/report/index?id={interim_id}"]
    with timeline.sessions() as db:
        item = db.scalar(select(Notification))
        assert (item.status, item.attempts, item.grant_id) == ("sent", 1, grant_id)


def test_suppression_follows_published_themes_and_frozen_fallback_flag(timeline, wechat):
    grant_id = authorize(timeline.client)
    adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
    direct_id = publish_article(timeline, DIRECT_AT, adjacent=False)
    (interim_id,) = run_digest_cycle(timeline, DIRECT_AT + timedelta(minutes=5))
    client = timeline.client
    url = f"/api/admin/digests/{interim_id}"
    issue = client.get(url).raise_for_status().json()
    edited_content = {
        **issue["content"],
        "themes": [theme for theme in issue["content"]["themes"] if adjacent_id in theme["article_ids"]],
        "omitted_articles": [{"article_id": direct_id, "reason": "本次人工修订未收录"}],
    }
    edited = (
        client.put(url, json={"expected_revision": issue["revision"], "content": edited_content})
        .raise_for_status()
        .json()
    )

    with timeline.sessions() as db:
        target = notifications.target(db, "daily", interim_id)
        assert not target[-1]
        task = digests.latest_task(db, db.get(DigestIssue, interim_id))
        snapshot = task.source_snapshot
        task.source_snapshot = {
            **snapshot,
            "articles": [article for article in snapshot["articles"] if article["id"] == adjacent_id],
        }
        db.flush()
        assert not notifications.target(db, "daily", interim_id)[-1]
        articles = [
            {
                **article,
                "morning_fallback": True,
                "content": {**article["content"], "basis": "依据论文全文"},
            }
            if article["id"] == adjacent_id
            else article
            for article in snapshot["articles"]
        ]
        task.source_snapshot = {**snapshot, "articles": articles}
        db.commit()
    client.post(
        url + "/publish", json={"expected_revision": edited["revision"], "evidence_reviewed": True}
    ).raise_for_status()
    assert report_article_ids(client, interim_id) == [adjacent_id]
    notifications.tick.run()
    assert wechat == []
    with timeline.sessions() as db:
        assert db.scalar(select(Notification)).status == "cancelled"
        assert db.get(NotificationGrant, grant_id).status == "accepted"


def test_scheduled_daily_and_weekly_still_notify_for_only_fallback(timeline, wechat, monkeypatch):
    daily_grant = authorize(timeline.client)
    weekly_grant = authorize(timeline.client, "weekly")
    adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
    (friday_id,) = run_digest_cycle(timeline, FRIDAY_CUTOFF + timedelta(minutes=15))
    assert report_article_ids(timeline.client, friday_id) == [adjacent_id]
    notifications.tick.run()

    run_digest_cycle(timeline, FRIDAY_CUTOFF.replace(hour=17, minute=5))
    with timeline.sessions() as db:
        weekly = db.scalar(select(DigestIssue).where(DigestIssue.kind == "weekly"))
        weekly_id, task_id = weekly.id, digests.latest_task(db, weekly).id
    monkeypatch.setattr(worker, "run_generation", lambda task, _: (digest_output(task.source_snapshot), {}))
    digest_worker.generate_digest.run(task_id)
    url = f"/api/admin/digests/{weekly_id}"
    issue = timeline.client.get(url).raise_for_status().json()
    timeline.client.post(
        url + "/publish", json={"expected_revision": issue["revision"], "evidence_reviewed": True}
    ).raise_for_status()
    assert report_article_ids(timeline.client, weekly_id) == [adjacent_id]
    notifications.tick.run()
    assert wechat == [f"pages/report/index?id={friday_id}", f"pages/report/index?id={weekly_id}"]
    with timeline.sessions() as db:
        assert db.get(NotificationGrant, daily_grant).status == "consumed"
        assert db.get(NotificationGrant, weekly_grant).status == "consumed"


def test_weekly_selection_keeps_adjacent_article_already_in_interim(timeline):
    adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
    direct_id = publish_article(timeline, DIRECT_AT, adjacent=False)
    (interim_id,) = run_digest_cycle(timeline, DIRECT_AT + timedelta(minutes=5))
    assert set(report_article_ids(timeline.client, interim_id)) == {adjacent_id, direct_id}

    run_digest_cycle(timeline, FRIDAY_CUTOFF.replace(hour=17, minute=5))
    with timeline.sessions() as db:
        weekly = db.scalar(select(DigestIssue).where(DigestIssue.kind == "weekly"))
        task = digests.latest_task(db, weekly)
        assert task.automatic and task.status == "queued"
        assert [article["id"] for article in task.source_snapshot["articles"]] == [adjacent_id, direct_id]
        assert task.source_snapshot["articles"][0]["content"]["basis"].startswith(MORNING_FALLBACK_LABEL)


def test_adjacent_marker_is_in_details_but_absent_from_list_fields(timeline):
    adjacent_id = publish_article(timeline, ADJACENT_AT, adjacent=True)
    (interim_id,) = run_digest_cycle(timeline, EVENING)
    client = timeline.client
    latest = client.get("/api/reader/articles").raise_for_status().json()["items"][0]
    detail = client.get(f"/api/reader/articles/{adjacent_id}").raise_for_status().json()
    assert latest["id"] == adjacent_id and latest["content"]["category"] == "application"
    assert detail["content"]["basis"].startswith(MORNING_FALLBACK_LABEL)
    assert MORNING_FALLBACK_LABEL not in json.dumps(latest, ensure_ascii=False)
    assert MORNING_FALLBACK_LABEL not in json.dumps(latest_daily_cards(client), ensure_ascii=False)
    report = client.get(f"/api/digests/{interim_id}").raise_for_status().json()
    insight = report["content"]["themes"][0]["insight"]
    assert insight["blocks"][0]["text"].startswith(MORNING_FALLBACK_LABEL)
    assert MORNING_FALLBACK_LABEL not in insight["lead"]


@pytest.mark.parametrize(
    ("title", "status"),
    [
        ("工厂故障诊断新品发布：欢迎联系我们申请演示", "candidate"),
        ("设备培训不足导致的故障诊断：某厂现场验证", "no_candidate"),
        ("Chemical plant virtual sensing reduces off-spec product", "no_candidate"),
    ],
)
def test_adjacent_title_filter_accepts_pitch_and_skips_two_application_headlines(timeline, title, status):
    with timeline.sessions() as db:
        plan, run = seed(db, timeline.ids)
        record = candidate(db, plan, run, "title-example", title)
        result = morning_supply.inspect_supply(db, AT)
        assert result["status"] == status
        assert result.get("item_id") == (record.id if status == "candidate" else None)
