import json
from datetime import timedelta
from sqlalchemy import select
from app.models import AuditEntry, LoginSession, Member, now
from conftest import sign_in


def login(client, username, password):
    client.cookies.clear()
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    if r.status_code == 200:
        client.headers["x-csrf-token"] = r.json()["csrf_token"]
    return r


def test_create_first_password_and_revoke_all_sessions(admin):
    c, sessions, _ = admin
    created = c.post("/api/admin/members", json={"username": "reader01", "display_name": "reader01"})
    assert created.status_code == 201
    issued = created.json()
    temporary = issued["temporary_password"]
    uid = issued["member"]["id"]
    assert issued["member"]["must_change_password"]
    assert "password_hash" not in issued["member"]
    assert login(c, "reader01", temporary).status_code == 200
    old_cookie = c.cookies.get("intel_session")
    assert login(c, "reader01", temporary).status_code == 200
    assert c.get("/api/reader/overview").status_code == 200
    assert c.get("/api/reader/preferences").status_code == 428
    assert c.get("/api/auth/session").status_code == 200
    assert (
        c.post(
            "/api/auth/password", json={"current_password": "wrong", "new_password": "new-password-123"}
        ).status_code
        == 400
    )
    assert (
        c.post(
            "/api/auth/password", json={"current_password": temporary, "new_password": "short"}
        ).status_code
        == 422
    )
    assert (
        c.post(
            "/api/auth/password", json={"current_password": temporary, "new_password": "new-password-123"}
        ).status_code
        == 204
    )
    with sessions() as db:
        assert not db.scalars(select(LoginSession).where(LoginSession.member_id == uid)).all()
        assert not db.get(Member, uid).must_change_password
        logs = str([a.details for a in db.scalars(select(AuditEntry))])
        assert temporary not in logs and "new-password-123" not in logs
    c.cookies.set("intel_session", old_cookie)
    assert c.get("/api/auth/session").status_code == 401
    assert login(c, "reader01", temporary).status_code == 401
    assert login(c, "reader01", "new-password-123").status_code == 200
    assert c.get("/api/reader/overview").status_code == 200
    assert c.get("/api/admin/operations").status_code == 403


def test_reset_revokes_session_and_cannot_reset_admin(admin):
    c, sessions, ids = admin
    reader = login(c, "reader", "test-password-123")
    old_cookie = c.cookies.get("intel_session")
    assert reader.status_code == 200
    assert c.post("/api/admin/members/" + ids["reader"] + "/reset-password").status_code == 403
    sign_in(c)
    assert c.post("/api/admin/members/" + ids["admin"] + "/reset-password").status_code == 409
    r = c.post("/api/admin/members/" + ids["reader"] + "/reset-password")
    assert r.status_code == 200
    c.cookies.clear()
    c.cookies.set("intel_session", old_cookie)
    assert c.get("/api/auth/session").status_code == 401
    assert login(c, "reader", "test-password-123").status_code == 401
    assert login(c, "reader", r.json()["temporary_password"]).json()["member"]["must_change_password"]


def test_change_password_requires_csrf_and_limits_guesses(env):
    c, _, _ = env
    sign_in(c, "reader")
    payload = {"current_password": "wrong", "new_password": "new-password-123"}
    csrf = c.headers.pop("x-csrf-token")
    assert c.post("/api/auth/password", json=payload).status_code == 403
    c.headers["x-csrf-token"] = csrf
    for _ in range(5):
        assert c.post("/api/auth/password", json=payload).status_code == 400
    assert c.post("/api/auth/password", json=payload).status_code == 429


def test_disable_reenable_does_not_revive_sessions(env):
    c, _, ids = env
    sign_in(c, "reader")
    cookie = c.cookies.get("intel_session")
    sign_in(c)
    path = "/api/admin/members/" + ids["reader"]
    assert c.patch(path, json={"active": False}).status_code == 200
    assert c.patch(path, json={"active": True}).status_code == 200
    c.cookies.clear()
    c.cookies.set("intel_session", cookie)
    assert c.get("/api/auth/session").status_code == 401


def test_duplicate_account_and_role_injection_rejected(admin):
    c, _, _ = admin
    assert (
        c.post("/api/admin/members", json={"username": "reader", "display_name": "读者"}).status_code == 409
    )
    assert (
        c.post(
            "/api/admin/members", json={"username": "other", "display_name": "读者", "role": "admin"}
        ).status_code
        == 422
    )


def test_operations_missing_stale_and_fresh(admin):
    from app.config import settings

    c, _, _ = admin
    assert c.get("/api/admin/operations").json()["status"] == "unknown"
    p = settings.data_dir / "operations/latest.json"
    p.parent.mkdir(parents=True)
    for minutes, stale in [(0, False), (4, True)]:
        p.write_text(
            json.dumps(
                {"checked_at": (now() - timedelta(minutes=minutes)).isoformat(), "status": "ok", "checks": []}
            )
        )
        r = c.get("/api/admin/operations").json()
        assert r["stale"] == stale
        assert r["status"] == ("unknown" if stale else "ok")
    p.write_text("bad json")
    assert c.get("/api/admin/operations").json()["status"] == "unknown"


def test_postgres_login_and_reset_serialize(admin, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from fastapi.testclient import TestClient
    from sqlalchemy import event
    from app import main
    import pytest

    c, sessions, ids = admin
    engine = sessions.kw["bind"]
    if engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locking requires a dedicated PostgreSQL test database")
    entered, release, reset_started = threading.Event(), threading.Event(), threading.Event()
    original = main.verify_password
    with sessions() as db:
        reader_hash = db.get(Member, ids["reader"]).password_hash

    def pause_login(password, stored):
        result = original(password, stored)
        if stored == reader_hash:
            entered.set()
            assert release.wait(10)
        return result

    def observe(_conn, _cursor, statement, params, _context, _many):
        if (
            threading.current_thread().name.startswith("AnyIO")
            and "FOR UPDATE" in statement
            and isinstance(params, dict)
            and ids["reader"] in params.values()
        ):
            if entered.is_set():
                reset_started.set()

    monkeypatch.setattr(main, "verify_password", pause_login)
    event.listen(engine, "before_cursor_execute", observe)

    def sign_reader():
        with TestClient(main.app) as reader:
            result = reader.post(
                "/api/auth/login", json={"username": "reader", "password": "test-password-123"}
            )
            assert result.status_code == 200
            return reader.cookies.get("intel_session")

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            logging_in = pool.submit(sign_reader)
            assert entered.wait(10)
            resetting = pool.submit(c.post, "/api/admin/members/" + ids["reader"] + "/reset-password")
            try:
                assert reset_started.wait(10)
            finally:
                release.set()
            cookie = logging_in.result(timeout=10)
            assert resetting.result(timeout=10).status_code == 200
        c.cookies.clear()
        c.cookies.set("intel_session", cookie)
        assert c.get("/api/auth/session").status_code == 401
    finally:
        release.set()
        event.remove(engine, "before_cursor_execute", observe)
