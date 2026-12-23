from copy import deepcopy
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app import digests, reader
from app.models import DigestSchedule, Member, ReaderArticleState
from conftest import full_content, sign_in


@pytest.fixture
def article(parsed):
    client, sessions, ids, doc, evidence = parsed
    content = full_content(evidence["id"])
    content["title"] = "Litmus Edge 振动分析新能力"
    content["publisher"] = "Litmus"
    content["summary"]["reading"] = "设备上下文与健康参考"
    a = client.post("/api/admin/articles", json={"event_key": "reader-sample", "content": content}).json()
    a = client.post(
        f"/api/admin/articles/{a['id']}/publish",
        json={"expected_revision": a["revision"], "evidence_reviewed": True},
    ).json()
    return client, sessions, ids, a


def test_member_state_isolation_and_relogin(article):
    client, sessions, ids, a = article
    sign_in(client, "reader")
    url = "/api/reader/articles/" + a["id"] + "/state"
    for _ in range(2):
        r = client.put(url, json={"favorite": True, "read": True})
        assert r.status_code == 200
    overview = client.get("/api/reader/overview").json()
    assert (overview["favorites"], overview["history"], overview["unread"]) == (1, 1, 0)
    with sessions() as db:
        assert len(db.scalars(select(ReaderArticleState)).all()) == 1
    client.post("/api/auth/logout")
    assert client.get("/api/reader/overview").json()["favorites"] == 0
    sign_in(client)
    assert client.get("/api/reader/overview").json()["favorites"] == 0
    sign_in(client, "reader")
    assert client.get("/api/reader/articles?collection=favorites").json()["items"][0]["id"] == a["id"]
    assert client.put(url, json={"favorite": False}).json()["favorite"] is False
    assert client.get("/api/reader/overview").json()["history"] == 1


def test_topics_search_use_published_version_only(article):
    client, sessions, ids, a = article
    draft = deepcopy(a["content"])
    draft["title"] = "Secret 未发布标题"
    draft["publisher"] = "Secret Publisher"
    draft["category"] = "agent"
    draft["summary"]["reading"] = "Device Agent"
    client.put("/api/admin/articles/" + a["id"], json={"expected_revision": a["revision"], "content": draft})
    sign_in(client, "reader")
    assert client.get("/api/reader/articles?q=Secret").json()["total"] == 0
    items = client.get("/api/reader/articles?q=litmus").json()["items"]
    assert len(items) == 1 and "sources" not in items[0] and "reading" not in items[0]["content"]
    assert client.get("/api/reader/articles?q=异常筛查").json()["total"] == 1
    products = client.get("/api/reader/topics?facet=product").json()["items"]
    assert [t["name"] for t in products] == ["Litmus Edge"]
    fields = client.get("/api/reader/topics?facet=field").json()["items"]
    assert next(t["count"] for t in fields if t["id"] == "field:phm") == 1
    assert client.get("/api/reader/articles?topic_id=product:litmus-edge").json()["total"] == 1
    assert client.get("/api/reader/articles?q=%").json()["total"] == 0


def test_withdrawn_hidden_in_lists_states_and_counts(article):
    client, sessions, ids, a = article
    sign_in(client, "reader")
    client.put("/api/reader/articles/" + a["id"] + "/state", json={"favorite": True, "read": True})
    client.put("/api/reader/topics/product:litmus-edge/follow", json={"followed": True})
    sign_in(client)
    client.post("/api/admin/articles/" + a["id"] + "/withdraw", json={"expected_revision": a["revision"]})
    sign_in(client, "reader")
    o = client.get("/api/reader/overview").json()
    assert o["total"] == o["favorites"] == o["history"] == 0
    assert client.get("/api/reader/articles?collection=favorites").json()["total"] == 0
    assert client.get("/api/reader/articles/" + a["id"]).status_code == 404
    assert client.put("/api/reader/articles/" + a["id"] + "/state", json={"read": True}).status_code == 404
    followed = client.get("/api/reader/topics?followed=true").json()["items"]
    assert followed[0]["count"] == 0
    assert (
        client.put("/api/reader/topics/product:litmus-edge/follow", json={"followed": False}).status_code
        == 200
    )


def test_preferences_follow_permissions_and_disabled_member(article):
    client, sessions, ids, a = article
    sign_in(client, "reader")
    assert client.put("/api/reader/topics/missing/follow", json={"followed": True}).status_code == 404
    p = {"daily": True, "major": False, "weekly": True}
    assert client.put("/api/reader/preferences", json=p).status_code == 200
    assert client.get("/api/reader/preferences").json() == {**p, "channel_status": "not_connected"}
    for _ in range(2):
        assert client.put("/api/reader/topics/field:phm/follow", json={"followed": True}).status_code == 200
    assert client.get("/api/reader/overview").json()["follows"] == 1
    csrf = client.headers.pop("x-csrf-token")
    assert client.put("/api/reader/preferences", json=p).status_code == 403
    client.headers["x-csrf-token"] = csrf
    with sessions() as db:
        db.get(Member, ids["reader"]).active = False
        db.commit()
    for route in ["/overview", "/articles", "/topics", "/preferences", "/articles/" + a["id"]]:
        assert client.get("/api/reader" + route).status_code == 403


def test_draft_and_pagination_stable(article):
    client, sessions, ids, a = article
    for i in range(3):
        x = client.post(
            "/api/admin/articles", json={"event_key": "reader-extra-" + str(i), "content": a["content"]}
        ).json()
        if i < 2:
            client.post(
                "/api/admin/articles/" + x["id"] + "/publish",
                json={"expected_revision": x["revision"], "evidence_reviewed": True},
            )
    sign_in(client, "reader")
    assert client.get("/api/reader/articles/" + x["id"]).status_code == 404
    assert (
        client.put("/api/reader/articles/" + x["id"] + "/state", json={"favorite": True}).status_code == 404
    )
    ids = []
    for offset in range(3):
        data = client.get("/api/reader/articles", params={"limit": 1, "offset": offset}).json()
        assert data["total"] == 3
        ids.append(data["items"][0]["id"])
    assert len(set(ids)) == 3
    assert client.get("/api/reader/articles?offset=3&limit=1").json()["items"] == []


def test_guest_reads_published_content_without_private_state_or_writes(article):
    client, sessions, ids, a = article
    sign_in(client, "reader")
    route = "/api/reader/articles/" + a["id"]
    assert client.put(route + "/state", json={"favorite": True, "read": True}).status_code == 200
    assert client.put("/api/reader/topics/field:phm/follow", json={"followed": True}).status_code == 200
    sign_in(client)
    draft = client.post(
        "/api/admin/articles", json={"event_key": "guest-hidden", "content": a["content"]}
    ).json()
    client.post("/api/auth/logout")
    assert client.get("/api/reader/articles").json()["total"] == 1
    detail = client.get(route).json()
    assert detail["content"]["title"] == a["content"]["title"]
    assert detail["read_at"] is None and not detail["favorite"]
    overview = client.get("/api/reader/overview").json()
    assert overview["favorites"] == overview["history"] == overview["follows"] == 0
    assert client.get("/api/reader/topics/field:phm").json()["followed"] is False
    assert client.get("/api/reader/articles?q=Litmus").json()["total"] == 1
    assert client.get("/api/reader/articles/" + draft["id"]).status_code == 404
    for url in [
        "/api/reader/articles?collection=favorites",
        "/api/reader/articles?collection=history",
        "/api/reader/topics?followed=true",
        "/api/reader/preferences",
        "/api/admin/articles",
    ]:
        assert client.get(url).status_code == 401
    assert client.put(route + "/state", json={"favorite": True}).status_code == 401
    assert client.put("/api/reader/topics/field:phm/follow", json={"followed": True}).status_code == 401
    # A stale login cookie still permits public reading without returning personal records.
    client.cookies.set("intel_session", "expired", path="/api")
    assert client.get(route).status_code == 200
    assert client.get("/api/reader/overview").json()["favorites"] == 0
    assert client.get("/api/auth/session").status_code == 401


def test_overview_gives_next_workday_digest_only_when_schedule_is_enabled(article, monkeypatch):
    client, sessions, ids, _ = article
    # 2026 年 12 月 25 日是周五，日报已在 08:30 出刊，下一期在周一。
    at = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(reader, "now", lambda: at)
    with sessions() as db:
        schedule = DigestSchedule(
            id="team",
            enabled=False,
            config=digests.ScheduleConfig().model_dump(),
            requested_by=ids["admin"],
            next_daily=at,
            next_weekly=at,
        )
        db.add(schedule)
        db.commit()
        assert reader.overview(None, db)["next_daily_at"] is None
        schedule.enabled = True
        db.commit()
        assert reader.overview(None, db)["next_daily_at"] == datetime(2026, 12, 28, 0, 30, tzinfo=timezone.utc)
