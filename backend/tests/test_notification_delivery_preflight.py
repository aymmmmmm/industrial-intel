from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import test_morning_reader_impact as morning_reader_impact
from sqlalchemy import select

from app import notifications
from app.config import settings
from app.models import Notification, NotificationGrant, WechatBinding
from conftest import sign_in
from test_morning_reader_impact import DIRECT_AT, publish_article, run_digest_cycle

TEMPLATE_ID = "test_daily_template_1234567890"
NEW_TEMPLATE_ID = "test_daily_template_0987654321"
STABLE_TOKEN = "/cgi-bin/stable_token"
SEND = "/cgi-bin/message/subscribe/send"
timeline_fixture = morning_reader_impact.timeline


@pytest.fixture
def delivery(timeline_fixture, monkeypatch):
    timeline = timeline_fixture
    monkeypatch.setattr(notifications, "SessionLocal", timeline.sessions)
    monkeypatch.setattr(notifications, "secret", lambda: "test-secret")
    monkeypatch.setattr(settings, "wechat_sending_enabled", True)
    transport = SimpleNamespace(template=TEMPLATE_ID, requests=[], token=None, send=None)
    monkeypatch.setattr(
        notifications,
        "templates",
        lambda: {"daily": {"id": transport.template, "fields": {"thing1": "title"}}}
        if transport.template
        else {},
    )

    def fake_wechat(request):
        transport.requests.append(request.url.path)
        if request.url.path == STABLE_TOKEN:
            return (
                transport.token(request)
                if transport.token
                else httpx.Response(200, json={"access_token": "test-token"})
            )
        if request.url.path == SEND:
            return transport.send(request) if transport.send else httpx.Response(200, json={"errcode": 0})
        pytest.fail(f"Unexpected WeChat path: {request.url.path}")

    client_factory = httpx.Client
    monkeypatch.setattr(
        notifications.httpx,
        "Client",
        lambda **kwargs: client_factory(transport=httpx.MockTransport(fake_wechat), **kwargs),
    )
    with timeline.sessions() as db:
        db.add(WechatBinding(member_id=timeline.ids["reader"], openid="test-openid"))
        db.commit()
    sign_in(timeline.client, "reader")
    timeline.client.put(
        "/api/reader/preferences", json={"daily": True, "major": False, "weekly": False}
    ).raise_for_status()
    sign_in(timeline.client)
    publish_article(timeline, DIRECT_AT, adjacent=False)
    (target_id,) = run_digest_cycle(timeline, DIRECT_AT + timedelta(minutes=5))
    with timeline.sessions() as db:
        item_id = db.scalar(select(Notification.id).where(Notification.target_id == target_id))
    assert item_id
    return timeline, transport, item_id


def confirm(timeline, template_id=TEMPLATE_ID):
    sign_in(timeline.client, "reader")
    payload = {"kind": "daily", "template_id": template_id, "receipt_id": str(uuid4())}
    path = "/api/reader/notifications/confirm"
    receipt = timeline.client.post(path, json=payload).raise_for_status().json()
    assert receipt["status"] == "accepted"
    assert timeline.client.post(path, json=payload).raise_for_status().json() == receipt
    sign_in(timeline.client)
    return receipt["id"]


def state(timeline, item_id, grant_id):
    with timeline.sessions() as db:
        item = db.get(Notification, item_id)
        return item.status, item.attempts, item.grant_id, db.get(NotificationGrant, grant_id).status


def timeout(request):
    raise httpx.ReadTimeout("No response", request=request)


def test_daily_confirmed_grant_delivers_once(delivery):
    timeline, transport, item_id = delivery
    grant_id = confirm(timeline)
    notifications.tick.run()
    notifications.tick.run()
    assert transport.requests == [STABLE_TOKEN, SEND]
    assert state(timeline, item_id, grant_id) == ("sent", 1, grant_id, "consumed")


def test_token_timeout_releases_grant_and_retries_only_when_due(delivery):
    timeline, transport, item_id = delivery
    grant_id = confirm(timeline)
    transport.token = timeout
    notifications.tick.run()
    assert state(timeline, item_id, grant_id) == ("queued", 1, None, "accepted")
    transport.token = None
    notifications.tick.run()
    assert transport.requests == [STABLE_TOKEN]
    timeline.clock.current += timedelta(minutes=5)
    notifications.tick.run()
    assert transport.requests == [STABLE_TOKEN, STABLE_TOKEN, SEND]
    assert state(timeline, item_id, grant_id) == ("sent", 2, grant_id, "consumed")


def test_repeated_token_timeouts_stop_after_three_and_preserve_the_grant(delivery):
    timeline, transport, item_id = delivery
    grant_id = confirm(timeline)
    transport.token = timeout
    for _ in range(4):
        notifications.tick.run()
        timeline.clock.current += timedelta(minutes=5)
    assert transport.requests == [STABLE_TOKEN] * 3
    assert state(timeline, item_id, grant_id) == ("failed", 3, None, "accepted")


def test_invalid_credentials_release_grant_without_automatic_retry(delivery):
    timeline, transport, item_id = delivery
    grant_id = confirm(timeline)
    transport.token = lambda _: httpx.Response(200, json={"errcode": 40013})
    notifications.tick.run()
    timeline.clock.current += timedelta(minutes=5)
    notifications.tick.run()
    assert transport.requests == [STABLE_TOKEN]
    assert state(timeline, item_id, grant_id) == ("failed", 1, None, "accepted")


@pytest.mark.parametrize("new_template", [None, NEW_TEMPLATE_ID])
def test_template_change_releases_grant_and_waits_for_current_authorization(delivery, new_template):
    timeline, transport, item_id = delivery
    old_grant = confirm(timeline)

    def change_template(_):
        transport.template = new_template
        return httpx.Response(200, json={"access_token": "test-token"})

    transport.token = change_template
    notifications.tick.run()
    assert state(timeline, item_id, old_grant) == ("blocked", 1, None, "accepted")
    assert transport.requests == [STABLE_TOKEN]
    transport.template = NEW_TEMPLATE_ID
    new_grant = confirm(timeline, NEW_TEMPLATE_ID)
    transport.token = None
    timeline.clock.current += timedelta(minutes=5)
    notifications.tick.run()
    assert state(timeline, item_id, new_grant) == ("sent", 2, new_grant, "consumed")
    assert state(timeline, item_id, old_grant)[-1] == "accepted"
    assert transport.requests == [STABLE_TOKEN, STABLE_TOKEN, SEND]


@pytest.mark.parametrize("send_result", ["rejected", "timeout", "invalid"])
def test_send_response_keeps_auth_tied_to_attempt(delivery, send_result):
    timeline, transport, item_id = delivery
    grant_id = confirm(timeline)
    if send_result == "timeout":
        transport.send = timeout
    else:
        transport.send = lambda _: httpx.Response(
            200, json={"errcode": 43101 if send_result == "rejected" else False}
        )
    notifications.tick.run()
    timeline.clock.current += timedelta(minutes=5)
    notifications.tick.run()
    assert transport.requests == [STABLE_TOKEN, SEND]
    expected = (
        ("failed", 1, grant_id, "reserved")
        if send_result == "rejected"
        else ("unknown", 1, grant_id, "consumed")
    )
    assert state(timeline, item_id, grant_id) == expected
    retry = timeline.client.post(f"/api/admin/notifications/{item_id}/retry")
    assert retry.status_code == (200 if send_result == "rejected" else 409)


def test_daily_expiring_during_token_refresh_preserves_grant(delivery):
    timeline, transport, item_id = delivery
    grant_id = confirm(timeline)

    def next_day(_):
        timeline.clock.current += timedelta(minutes=2)
        return httpx.Response(200, json={"access_token": "test-token"})

    timeline.clock.current = DIRECT_AT.replace(hour=23, minute=59)
    transport.token = next_day
    notifications.tick.run()
    assert transport.requests == [STABLE_TOKEN]
    assert state(timeline, item_id, grant_id) == ("cancelled", 1, None, "accepted")
