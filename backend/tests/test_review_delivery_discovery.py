from datetime import timedelta
import pytest
from sqlalchemy import select, func
from app import worker, notifications, discovery
from app.config import settings
from app.models import (
    Notification,
    NotificationGrant,
    ReaderPreferences,
    WechatBinding,
    DiscoverySearch,
    ImportTask,
    now,
)
from conftest import full_content, sign_in
from test_generation import output


@pytest.fixture
def published(parsed):
    client, sessions, ids, doc, evidence = parsed
    a = client.post(
        "/api/admin/articles", json={"event_key": doc["final_url"], "content": full_content(evidence["id"])}
    ).json()
    a = client.post(
        f"/api/admin/articles/{a['id']}/publish",
        json={"expected_revision": a["revision"], "evidence_reviewed": True},
    ).json()
    return client, sessions, ids, doc, a


def test_candidate_preserves_published_and_requires_explicit_apply(published, monkeypatch):
    c, sessions, ids, doc, a = published
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: True)
    raw = output(doc)
    raw["content"]["title"] = "全文核对后的候选文章"
    monkeypatch.setattr(worker, "run_generation", lambda *args: (raw, {}))
    url = f"/api/admin/articles/{a['id']}"
    request = {
        "document_version_id": doc["id"],
        "category": "phm",
        "publisher": "测试期刊",
        "nature": "paper",
        "expected_revision": a["revision"],
        "request_key": "revision-one-test",
    }
    response = c.post(url + "/candidates", json=request)
    assert response.status_code == 202, response.text
    task = response.json()
    assert c.post(url + "/candidates", json=request).json()["id"] == task["id"]
    worker.generate_article.run(task["id"])
    candidate = c.get(url + "/candidates").json()["items"][0]
    assert candidate["status"] == "succeeded", candidate
    assert c.get(url).json()["content"]["title"] == a["content"]["title"]
    assert c.get("/api/articles/" + a["id"]).json()["content"]["title"] == a["content"]["title"]
    applied = c.post(url + f"/candidates/{task['id']}/apply", json={"expected_revision": a["revision"]})
    assert applied.status_code == 200, applied.text
    assert applied.json()["content"]["title"] == "全文核对后的候选文章"
    assert c.get("/api/articles/" + a["id"]).json()["content"]["title"] == a["content"]["title"]
    assert c.get(url + "/versions/1").json()["content"] == a["content"]
    assert (
        c.post(
            url + f"/candidates/{task['id']}/apply", json={"expected_revision": applied.json()["revision"]}
        ).status_code
        == 409
    )
    request.update(expected_revision=applied.json()["revision"], request_key="revision-two-test")
    second = c.post(url + "/candidates", json=request).json()
    worker.generate_article.run(second["id"])
    edited = c.put(
        url,
        json={
            "expected_revision": applied.json()["revision"],
            "content": {**applied.json()["content"], "title": "人工修改"},
        },
    ).json()
    assert (
        c.post(
            url + f"/candidates/{second['id']}/apply", json={"expected_revision": edited["revision"]}
        ).status_code
        == 409
    )
    c.post("/api/auth/logout")
    sign_in(c, "reader")
    assert c.get(url + "/candidates").status_code == 403


@pytest.fixture
def delivery(published, monkeypatch, tmp_path):
    c, sessions, ids, doc, a = published
    monkeypatch.setattr(notifications, "SessionLocal", sessions)
    monkeypatch.setattr(notifications, "configured", lambda: True)
    monkeypatch.setattr(
        notifications, "templates", lambda: {"major": {"id": "template-one", "fields": {"thing1": "title"}}}
    )
    monkeypatch.setattr(settings, "wechat_sending_enabled", True)
    with sessions() as db:
        db.add(ReaderPreferences(member_id=ids["reader"], daily=True, major=True, weekly=True))
        db.add(WechatBinding(member_id=ids["reader"], openid="test-openid"))
        db.add(
            NotificationGrant(
                member_id=ids["reader"],
                kind="major",
                template_id="template-one",
                status="accepted",
                expires_at=now() + timedelta(minutes=10),
            )
        )
        db.commit()
    response = c.post("/api/admin/notifications", json={"kind": "major", "target_id": a["id"]})
    assert response.json()["created"] == 1, response.text
    assert (
        c.post("/api/admin/notifications", json={"kind": "major", "target_id": a["id"]}).json()["created"]
        == 0
    )
    with sessions() as db:
        item_id = db.scalar(select(Notification.id))
    return c, sessions, ids, a, item_id


def test_observation_requires_a_matching_template_binding_consent_and_active_sender(delivery, monkeypatch):
    client, sessions, ids, _, _ = delivery
    url = "/api/admin/operations/observation"
    kinds = client.get(url).json()["notification_readiness"]["kinds"]
    assert kinds["daily"] == {"subscribers": 1, "bound": 1, "template": False, "authorized": 0, "ready": 0}
    assert kinds["major"]["authorized"] == kinds["major"]["ready"] == 1
    monkeypatch.setattr(settings, "wechat_sending_enabled", False)
    assert client.get(url).json()["notification_readiness"]["kinds"]["major"]["ready"] == 0
    with sessions() as db:
        db.delete(db.get(WechatBinding, ids["reader"]))
        db.commit()
    assert client.get(url).json()["notification_readiness"]["kinds"]["major"]["authorized"] == 0


def test_notification_duplicate_delivery_consumes_only_one_grant(delivery, monkeypatch):
    c, sessions, ids, a, item_id = delivery
    calls = []
    monkeypatch.setattr(notifications, "send_message", lambda *args: calls.append(args[2].page))
    notifications.deliver(item_id)
    notifications.deliver(item_id)
    assert calls == ["pages/article/index?id=" + a["id"]]
    with sessions() as db:
        item = db.get(Notification, item_id)
        assert item.status == "sent" and item.attempts == 1
        assert db.get(NotificationGrant, item.grant_id).status == "consumed"
    assert c.post("/api/admin/notifications/" + item_id + "/retry").status_code == 409


@pytest.mark.parametrize("uncertain", [False, True])
def test_notification_known_failure_and_unknown_have_distinct_retries(delivery, monkeypatch, uncertain):
    c, sessions, ids, a, item_id = delivery

    def fail(*args):
        raise notifications.DeliveryError("测试错误", uncertain=uncertain)

    monkeypatch.setattr(notifications, "send_message", fail)
    notifications.deliver(item_id)
    with sessions() as db:
        assert db.get(Notification, item_id).status == ("unknown" if uncertain else "failed")
    assert c.post("/api/admin/notifications/" + item_id + "/retry").status_code == (409 if uncertain else 200)


def test_notification_blocked_does_not_spend_grant_and_withdraw_cancels(delivery, monkeypatch):
    c, sessions, ids, a, item_id = delivery
    monkeypatch.setattr(settings, "wechat_sending_enabled", False)
    monkeypatch.setattr(notifications, "send_message", lambda *args: pytest.fail("must not send"))
    notifications.deliver(item_id)
    with sessions() as db:
        assert db.get(Notification, item_id).status == "blocked"
        assert db.scalar(select(NotificationGrant)).status == "accepted"
    c.post("/api/admin/articles/" + a["id"] + "/withdraw", json={"expected_revision": a["revision"]})
    notifications.deliver(item_id)
    with sessions() as db:
        assert db.get(Notification, item_id).status == "cancelled"


def test_reader_consent_is_idempotent_and_scoped(delivery, monkeypatch):
    c, sessions, ids, a, item_id = delivery
    c.post("/api/auth/logout")
    sign_in(c, "reader")
    assert c.get("/api/admin/notifications").status_code == 403
    r = c.post("/api/reader/notifications/prepare", json={"kind": "major"}).json()
    assert c.post("/api/reader/notifications/prepare", json={"kind": "major"}).json()["id"] == r["id"]
    for _ in range(2):
        assert (
            c.post("/api/reader/notifications/grants/" + r["id"], json={"result": "accept"}).status_code
            == 200
        )
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(NotificationGrant)) == 2
    c.post("/api/auth/logout")
    sign_in(c, "admin")
    assert c.post("/api/reader/notifications/grants/" + r["id"], json={"result": "accept"}).status_code == 404


def test_subscription_prepares_current_template_and_excludes_stale_grants(delivery, monkeypatch):
    c, sessions, _, _, _ = delivery
    c.post("/api/auth/logout")
    sign_in(c, "reader")
    path = "/api/reader/notifications/prepare"
    old = c.post(path, json={"kind": "major"}).json()
    monkeypatch.setattr(
        notifications, "templates", lambda: {"major": {"id": "template-two", "fields": {"thing1": "title"}}}
    )
    assert c.get("/api/reader/notifications").json()["grants"]["major"] == 0
    new = c.post(path, json={"kind": "major"}).json()
    assert new["id"] != old["id"] and new["template_id"] == "template-two"
    assert c.post(path, json={"kind": "major"}).json() == new
    assert c.post(f"/api/reader/notifications/grants/{old['id']}", json={"result": "accept"}).status_code == 409
    with sessions() as db:
        expired = db.get(NotificationGrant, new["id"])
        expired.expires_at = now() - timedelta(seconds=1)
        db.commit()
    fresh = c.post(path, json={"kind": "major"}).json()
    assert fresh["id"] != new["id"]
    receipt = c.post(f"/api/reader/notifications/grants/{fresh['id']}", json={"result": "accept"})
    assert receipt.json() == {"status": "accepted"}
    assert c.get("/api/reader/notifications").json()["grants"]["major"] == 1


def test_discovery_dedup_review_import_and_pause(admin, monkeypatch):
    c, sessions, ids = admin
    monkeypatch.setattr(discovery, "SessionLocal", sessions)
    calls = []
    monkeypatch.setattr(discovery, "dispatch", lambda i: calls.append(i) or True)
    monkeypatch.setattr(
        discovery,
        "search_results",
        lambda *args: [
            {"url": "https://new.example/release?utm_source=x", "title": "New platform", "date": None}
        ]
        * 2,
    )
    s = c.post(
        "/api/admin/discovery/searches",
        json={"query": "industrial AI", "category": "platform", "provider": "bing"},
    ).json()
    discovery.run(s["id"])
    result = c.get("/api/admin/discovery").json()
    assert len(result["candidates"]) == 1
    candidate = result["candidates"][0]
    assert candidate["url"] == "https://new.example/release"
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 0
    for _ in range(2):
        r = c.post(
            "/api/admin/discovery/candidates/" + candidate["id"] + "/review",
            json={"action": "import", "original_url": "https://vendor.example/official"},
        )
        assert r.status_code == 200, r.text
    assert len(calls) == 1
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 1
    assert (
        c.put(
            "/api/admin/discovery/searches/" + s["id"],
            json={"query": "industrial AI", "category": "platform", "provider": "bing", "enabled": False},
        ).status_code
        == 200
    )
    assert c.post("/api/admin/discovery/searches/" + s["id"] + "/check").status_code == 409


def test_discovery_errors_are_visible_and_back_off(admin, monkeypatch):
    c, sessions, ids = admin
    monkeypatch.setattr(discovery, "SessionLocal", sessions)

    def fail(*args):
        raise discovery.ImportFailure("来源返回 HTTP 429")

    monkeypatch.setattr(discovery, "search_results", fail)
    s = c.post(
        "/api/admin/discovery/searches", json={"query": "time series", "category": "timeseries"}
    ).json()
    discovery.run(s["id"])
    with sessions() as db:
        record = db.get(DiscoverySearch, s["id"])
        assert record.status == "failed" and "429" in record.error
        assert record.next_check_at > now() + timedelta(hours=1)


def test_bing_news_unwraps_publisher_link_without_fetching_it(monkeypatch):
    xml = b"<rss><channel><item><title>Release</title><link>https://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fvendor.example%2Frelease</link></item></channel></rss>"
    calls = []

    def download(url, **kwargs):
        calls.append(url)
        return xml, "text/xml", url

    monkeypatch.setattr(discovery, "download", download)
    found = discovery.search_results("industrial AI", "bing")
    assert found[0]["url"] == "https://vendor.example/release" and len(calls) == 1
    assert "bing.com/news/search?" in calls[0]


def test_concurrent_delivery_of_same_record_sends_once(delivery, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    c, sessions, ids, a, item_id = delivery
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    entered, release = threading.Event(), threading.Event()
    calls = []

    def send(*args):
        calls.append(item_id)
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(notifications, "send_message", send)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(notifications.deliver, item_id)
        assert entered.wait(5)
        second = pool.submit(notifications.deliver, item_id)
        second.result(timeout=5)
        release.set()
        first.result(timeout=5)
    assert calls == [item_id]


def test_template_configuration_rejects_unknown_fields(admin, monkeypatch, tmp_path):
    path = tmp_path / "templates.json"
    monkeypatch.setattr(settings, "wechat_templates_file", path)
    path.write_text(
        '{"daily":{"id":"template_12345678901234567890","fields":{"thing1":"title","time2":"time"}}}'
    )
    assert "daily" in notifications.templates()
    path.write_text('{"daily":{"id":"template_12345678901234567890","fields":{"phone1":"title"}}}')
    assert not notifications.templates()


def test_google_news_selects_chinese_locale_and_requires_original_link(admin, monkeypatch):
    from urllib.parse import parse_qs, urlsplit

    c, sessions, ids = admin
    captured = []

    def download(url, **kwargs):
        captured.append(url)
        return (
            b"<rss><channel><item><title>New platform</title><link>https://news.google.com/rss/articles/abc</link></item></channel></rss>",
            "text/xml",
            url,
        )

    monkeypatch.setattr(discovery, "download", download)
    found = discovery.search_results("工业数据平台", "google_news")
    params = parse_qs(urlsplit(captured[0]).query)
    assert params["hl"] == ["zh-CN"] and params["q"] == ["工业数据平台 when:7d"]
    monkeypatch.setattr(discovery, "SessionLocal", sessions)
    search = c.post(
        "/api/admin/discovery/searches",
        json={"query": "工业数据平台", "category": "platform", "provider": "google_news"},
    ).json()
    discovery.run(search["id"])
    candidate = c.get("/api/admin/discovery").json()["candidates"][0]
    assert (
        c.post(
            "/api/admin/discovery/candidates/" + candidate["id"] + "/review",
            json={"action": "import", "original_url": found[0]["url"]},
        ).status_code
        == 422
    )


def test_discovery_pagination_filters_and_review_notes(admin):
    from app.models import DiscoveryCandidate, AuditEntry

    c, sessions, ids = admin
    with sessions() as db:
        search = DiscoverySearch(
            query="industrial agent", category="agent", provider="bing", requested_by=ids["admin"]
        )
        db.add(search)
        db.flush()
        for i in range(105):
            db.add(
                DiscoveryCandidate(
                    search_id=search.id,
                    url=f"https://vendor.example/news/{i}",
                    title=f"Candidate {i}",
                    identity_key=f"test-{i}",
                    status="pending",
                )
            )
        db.commit()
    first = c.get("/api/admin/discovery?limit=100&status=pending").json()
    second = c.get("/api/admin/discovery?limit=100&offset=100&status=pending").json()
    assert first["total"] == 105 and len(second["candidates"]) == 5
    assert not ({x["id"] for x in first["candidates"]} & {x["id"] for x in second["candidates"]})
    candidate = second["candidates"][0]["id"]
    r = c.post(
        f"/api/admin/discovery/candidates/{candidate}/review",
        json={"action": "defer", "note": "待追溯厂商原始公告"},
    )
    assert r.status_code == 200 and r.json()["status"] == "pending"
    r = c.post(
        f"/api/admin/discovery/candidates/{candidate}/review",
        json={"action": "dismiss", "note": "同一事件重复线索"},
    )
    assert r.status_code == 200
    dismissed = c.get("/api/admin/discovery?status=dismissed").json()
    assert dismissed["total"] == 1 and dismissed["candidates"][0]["review_note"] == "同一事件重复线索"
    with sessions() as db:
        assert db.scalar(
            select(AuditEntry).where(
                AuditEntry.target_id == candidate, AuditEntry.action == "discovery.review"
            )
        )
