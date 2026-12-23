from copy import deepcopy
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import login_throttle, worker
from app.main import app
from app.models import ArticleVersion, DocumentVersion, ImportTask, LoginSession, Member, now
from conftest import HTML, full_content, sign_in


def test_member_permissions_csrf_and_logout(env):
    client, _, _ = env
    assert client.get("/api/articles").status_code == 401
    assert client.get("/api/admin/imports").status_code == 401
    sign_in(client, "reader")
    assert client.get("/api/articles").status_code == 200
    assert client.get("/api/admin/imports").status_code == 403
    session = client.get("/api/auth/session").json()
    assert not ({"password", "password_hash", "temporary_password"} & session["member"].keys())
    assert session["member"]["must_change_password"] is False
    assert client.post("/api/auth/logout", headers={"x-csrf-token": "wrong"}).status_code == 403
    assert client.post("/api/auth/logout", headers={"origin": "https://untrusted.example"}).status_code == 403
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/articles").status_code == 401


def test_member_disabled_and_session_expired(env):
    client, sessions, ids = env
    sign_in(client, "reader")
    with sessions() as db:
        db.get(Member, ids["reader"]).active = False
        db.commit()
    assert client.get("/api/articles").status_code == 403
    sign_in(client, "admin")
    with sessions() as db:
        token = db.scalar(select(LoginSession).where(LoginSession.member_id == ids["admin"]))
        token.expires_at = now() - timedelta(hours=1)
        db.commit()
    assert client.get("/api/articles").status_code == 401


def test_login_lockout(env, monkeypatch):
    client, _, _ = env
    for _ in range(5):
        assert (
            client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401
        )
    assert (
        client.post(
            "/api/auth/login", json={"username": "admin", "password": "test-password-123"}
        ).status_code
        == 429
    )
    # 其他来源地址的本人仍可登录；等待时间过后重新计数，再错一次不会继续锁定。
    other = TestClient(app, client=("203.0.113.9", 50000))
    correct = {"username": "admin", "password": "test-password-123"}
    assert other.post("/api/auth/login", json=correct).status_code == 200
    later = now() + login_throttle.WINDOW
    monkeypatch.setattr(login_throttle, "now", lambda: later)
    wrong = {"username": "admin", "password": "wrong"}
    assert client.post("/api/auth/login", json=wrong).status_code == 401
    assert client.post("/api/auth/login", json=correct).status_code == 200


def test_account_limit_stops_guessing_from_many_addresses(env):
    for number in range(login_throttle.ACCOUNT_LIMIT):
        login_throttle.record_failure("admin", f"198.51.100.{number}")
    assert login_throttle.blocked("admin", "203.0.113.9")
    assert not login_throttle.blocked("reader", "203.0.113.9")


def test_import_request_id_and_document_deduplication(parsed):
    client, sessions, _, doc, _ = parsed
    task = client.post(
        "/api/admin/imports",
        json={"url": "https://source.example/paper?utm_source=test#part", "request_key": "first-import"},
    )
    assert task.status_code == 202
    assert task.json()["status"] == "succeeded"
    assert (
        client.post(
            "/api/admin/imports", json={"url": "https://source.example/other", "request_key": "first-import"}
        ).status_code
        == 409
    )
    second = client.post(
        "/api/admin/imports", json={"url": "https://source.example/paper", "request_key": "second-import"}
    ).json()
    worker.import_document.run(second["id"])
    worker.import_document.run(second["id"])
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentVersion)) == 1
        assert db.get(ImportTask, second["id"]).version_id == doc["id"]
        assert db.get(ImportTask, second["id"]).attempts == 1


def test_changed_document_preserves_old_evidence(parsed, monkeypatch):
    client, sessions, _, doc, evidence = parsed
    monkeypatch.setattr(
        worker, "download", lambda url: (HTML.replace(b"400 Hz", b"800 Hz"), "text/html", url)
    )
    task = client.post(
        "/api/admin/imports", json={"url": "https://source.example/paper", "request_key": "changed-import"}
    ).json()
    worker.import_document.run(task["id"])
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentVersion)) == 2
    old = client.get(f"/api/admin/documents/{doc['id']}").json()
    assert "400 Hz" in old["blocks"][1]["text"]
    assert client.get("/api/admin/evidence").json()["items"][0]["quote"] == evidence["quote"]


def test_failed_import_and_dispatch_recovery(admin, monkeypatch):
    client, sessions, _ = admin
    monkeypatch.setattr(worker, "dispatch", lambda _: False)
    task = client.post(
        "/api/admin/imports", json={"url": "https://source.example/fail", "request_key": "queue-unavailable"}
    ).json()
    assert task["status"] == "queued" and "队列" in task["error"]
    monkeypatch.setattr(
        worker, "download", lambda _: (b"<html>empty</html>", "text/html", "https://source.example/fail")
    )
    for attempt in range(worker.MAX_IMPORT_ATTEMPTS):
        if attempt:
            assert client.post(f"/api/admin/imports/{task['id']}/retry").status_code == 200
        worker.import_document.run(task["id"])
    with sessions() as db:
        stored = db.get(ImportTask, task["id"])
        assert stored.status == "failed" and "未提取" in stored.error
    assert client.post(f"/api/admin/imports/{task['id']}/retry").status_code == 409


def test_evidence_must_quote_actual_document(parsed):
    client, _, _, doc, _ = parsed
    response = client.post(
        "/api/admin/evidence",
        json={
            "document_version_id": doc["id"],
            "block_id": "block-2",
            "quote": "This is not in the original",
            "claim": "不支持的事实",
            "nature": "paper",
        },
    )
    assert response.status_code == 422


def test_publish_edit_version_isolation_and_withdraw(parsed):
    client, sessions, _, _, evidence = parsed
    content = full_content(evidence["id"])
    created = client.post("/api/admin/articles", json={"event_key": "doi:10.1000/test", "content": content})
    assert created.status_code == 201
    article = created.json()
    url = f"/api/admin/articles/{article['id']}"
    public_url = f"/api/articles/{article['id']}"
    assert client.get(public_url).status_code == 404
    assert not client.get(url + "/checks").json()["errors"]
    assert (
        client.post(
            url + "/publish", json={"expected_revision": article["revision"], "evidence_reviewed": False}
        ).status_code
        == 422
    )
    published = client.post(
        url + "/publish", json={"expected_revision": article["revision"], "evidence_reviewed": True}
    ).json()
    assert client.get(public_url).json()["content"]["title"] == content["title"]
    revised = deepcopy(content)
    revised["title"], revised["category"] = "尚未发布的新标题", "agent"
    edit = client.put(url, json={"expected_revision": published["revision"], "content": revised})
    assert edit.status_code == 200
    current = edit.json()
    assert (
        client.put(url, json={"expected_revision": published["revision"], "content": revised}).status_code
        == 409
    )
    assert client.get(public_url).json()["content"]["title"] == content["title"]
    assert client.get("/api/articles?category=phm").json()["total"] == 1
    assert client.get("/api/articles?q=尚未发布").json()["total"] == 0
    republished = client.post(
        url + "/publish", json={"expected_revision": current["revision"], "evidence_reviewed": True}
    ).json()
    assert republished["first_published_at"] == published["first_published_at"]
    assert client.get(public_url).json()["content"]["title"] == revised["title"]
    assert (
        client.post(url + "/withdraw", json={"expected_revision": republished["revision"]}).status_code == 200
    )
    assert client.get(public_url).status_code == 404
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(ArticleVersion)) == 2


def test_missing_citation_and_event_identity(parsed):
    client, _, _, _, evidence = parsed
    content = full_content(evidence["id"])
    content["reading"]["blocks"][0]["evidence_ids"] = []
    article = client.post(
        "/api/admin/articles", json={"event_key": "https://doi.org/10.1000/TEST", "content": content}
    ).json()
    duplicate = client.post("/api/admin/articles", json={"event_key": "doi:10.1000/test", "content": content})
    assert duplicate.status_code == 409
    checks = client.get(f"/api/admin/articles/{article['id']}/checks").json()
    assert checks["errors"]
    assert (
        client.post(
            f"/api/admin/articles/{article['id']}/publish",
            json={"expected_revision": article["revision"], "evidence_reviewed": True},
        ).status_code
        == 422
    )
    assert (
        client.post("/api/admin/articles", json={"event_key": "   ", "content": content}).status_code == 422
    )


def test_blank_evidence_and_empty_table_cannot_publish(parsed):
    client, _, _, doc, evidence = parsed
    assert (
        client.post(
            "/api/admin/evidence",
            json={
                "document_version_id": doc["id"],
                "block_id": "block-2",
                "quote": " ",
                "claim": " ",
                "nature": "paper",
            },
        ).status_code
        == 422
    )
    content = full_content(evidence["id"])
    content["reading"]["blocks"] = [
        {"type": "table", "headers": ["项目", "结果"], "rows": [["", ""]], "evidence_ids": [evidence["id"]]}
    ]
    article = client.post(
        "/api/admin/articles", json={"event_key": "test:empty-table", "content": content}
    ).json()
    assert (
        client.post(
            f"/api/admin/articles/{article['id']}/publish",
            json={"expected_revision": article["revision"], "evidence_reviewed": True},
        ).status_code
        == 422
    )


def test_disable_member_from_admin_applies_existing_session(admin):
    client, _, ids = admin
    assert client.patch(f"/api/admin/members/{ids['admin']}", json={"active": False}).status_code == 409
    assert client.patch(f"/api/admin/members/{ids['reader']}", json={"active": False}).status_code == 200
    assert (
        client.post(
            "/api/auth/login", json={"username": "reader", "password": "test-password-123"}
        ).status_code
        == 401
    )
