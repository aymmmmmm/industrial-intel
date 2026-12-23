import pytest

from app import login_throttle, notifications
from app.models import Member, WechatBinding
from conftest import sign_in

PATH = "/api/reader/wechat/login"


@pytest.fixture
def wechat(env, monkeypatch):
    """用 code 直接代表微信返回的 openid；bad 表示凭据无效。"""
    monkeypatch.setattr(notifications, "secret", lambda: "test-secret")

    def session(path, **kwargs):
        code = kwargs["params"]["js_code"]
        return {"errcode": 40029} if code == "bad" else {"openid": code}

    monkeypatch.setattr(notifications, "wx_call", session)
    client, sessions, ids = env
    with sessions() as db:
        db.add(WechatBinding(member_id=ids["reader"], openid="reader-wechat"))
        db.commit()
    return env


def test_bound_wechat_signs_in_with_a_normal_session(wechat):
    client, _, ids = wechat
    response = client.post(PATH, json={"code": "reader-wechat"})
    assert response.status_code == 200
    body = response.json()
    assert body["member"]["id"] == ids["reader"]
    assert body.keys() == {"member", "csrf_token", "expires_at"}
    client.headers["x-csrf-token"] = body["csrf_token"]
    assert client.get("/api/reader/preferences").status_code == 200
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/reader/preferences").status_code == 401


def test_unbound_or_disabled_wechat_gets_no_session(wechat):
    client, sessions, ids = wechat
    assert client.post(PATH, json={"code": "someone-else"}).status_code == 404
    with sessions() as db:
        db.get(Member, ids["reader"]).active = False
        db.commit()
    assert client.post(PATH, json={"code": "reader-wechat"}).status_code == 403
    assert "intel_session" not in client.cookies


def test_invalid_codes_are_limited_without_blocking_password_login(wechat):
    client, _, _ = wechat
    for _ in range(login_throttle.CLIENT_LIMIT):
        assert client.post(PATH, json={"code": "bad"}).status_code == 422
    assert client.post(PATH, json={"code": "bad"}).status_code == 429
    sign_in(client, "reader")


def test_first_login_password_change_still_applies(wechat):
    client, sessions, ids = wechat
    with sessions() as db:
        db.get(Member, ids["reader"]).must_change_password = True
        db.commit()
    body = client.post(PATH, json={"code": "reader-wechat"}).json()
    assert body["member"]["must_change_password"] is True
    assert client.get("/api/reader/preferences").status_code == 428
