from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import notifications
from app.main import app
from app.models import AuditEntry, NotificationGrant, WechatBinding, now
from conftest import sign_in


CONFIRM = "/api/reader/notifications/confirm"
PREPARE = "/api/reader/notifications/prepare"
TEMPLATE_ID = "test-daily-template-id-one"


@pytest.fixture
def reader(env, monkeypatch):
    client, sessions, ids = env
    monkeypatch.setattr(notifications, "configured", lambda: True)
    monkeypatch.setattr(
        notifications, "templates", lambda: {kind: {"id": TEMPLATE_ID} for kind in ("daily", "weekly")}
    )
    with sessions() as db:
        for username, member_id in ids.items():
            db.add(WechatBinding(member_id=member_id, openid=f"openid-{username}"))
        db.commit()
    sign_in(client, "reader")
    return client, sessions, ids


def payload(**changes):
    return {"kind": "daily", "template_id": TEMPLATE_ID, "receipt_id": str(uuid4()), **changes}


def test_confirmation_retries_once_even_after_delivery_and_template_change(reader, monkeypatch):
    client, sessions, ids = reader
    request = payload()
    pending = client.post(PREPARE, json={"kind": "daily"}).json()["id"]
    first = client.post(CONFIRM, json=request)
    separate = client.post(CONFIRM, json=payload())
    assert first.status_code == separate.status_code == 200
    first_grant = first.json()["id"]
    assert len({first_grant, pending, separate.json()["id"]}) == 3
    with sessions() as db:
        assert db.get(NotificationGrant, pending).status == "pending"
        db.get(NotificationGrant, first_grant).status = "consumed"
        db.commit()

    monkeypatch.setattr(notifications, "templates", lambda: {"daily": {"id": "different-template"}})
    assert client.post(CONFIRM, json=request).json() == first.json()
    assert client.post(CONFIRM, json=payload()).status_code == 409
    with sessions() as db:
        assert db.get(NotificationGrant, first_grant).status == "consumed"
        assert len(db.scalars(select(NotificationGrant)).all()) == 3
        entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "wechat.consent")).all()
        assert len(entries) == 2
        entry = next(entry for entry in entries if entry.target_id == first_grant)
        assert entry.member_id == ids["reader"]
        assert entry.details == {**request, "result": "accept", "legacy_grant_id": None}


def test_invalid_or_reused_receipts_cannot_create_authorization(reader):
    client, sessions, _ = reader
    assert client.post(CONFIRM, json=payload(receipt_id="invalid")).status_code == 422
    assert client.post(CONFIRM, json=payload(template_id="wrong-template")).status_code == 409
    assert client.post(CONFIRM, json=payload(kind="major")).status_code == 409
    request = payload()
    assert client.post(CONFIRM, json=request).status_code == 200
    assert client.post(CONFIRM, json={**request, "kind": "weekly"}).status_code == 409
    assert client.post(CONFIRM, json={**request, "legacy_grant_id": str(uuid4())}).status_code == 409
    client.post("/api/auth/logout")
    sign_in(client, "admin")
    assert client.post(CONFIRM, json=request).status_code == 409
    with sessions() as db:
        assert len(db.scalars(select(NotificationGrant)).all()) == 1


def test_expired_legacy_pending_may_be_completed_only_with_its_explicit_receipt(reader):
    client, sessions, _ = reader
    legacy = client.post(PREPARE, json={"kind": "daily"}).json()["id"]
    pending = client.post(PREPARE, json={"kind": "weekly"}).json()["id"]
    with sessions() as db:
        db.get(NotificationGrant, legacy).expires_at = now() - timedelta(seconds=1)
        db.commit()
    legacy_path = f"/api/reader/notifications/grants/{legacy}"
    assert client.post(legacy_path, json={"result": "accept"}).status_code == 409
    assert client.post(CONFIRM, json=payload(kind="weekly", legacy_grant_id=legacy)).status_code == 409
    request = payload(legacy_grant_id=legacy)
    expected = {"id": legacy, "status": "accepted"}
    assert client.post(CONFIRM, json=request).json() == expected
    assert client.post(CONFIRM, json=request).json() == expected
    assert client.post(CONFIRM, json=payload(legacy_grant_id=legacy)).json() == expected
    assert client.post(legacy_path, json={"result": "accept"}).json() == {"status": "accepted"}

    client.post("/api/auth/logout")
    sign_in(client, "admin")
    assert client.post(CONFIRM, json=payload(legacy_grant_id=legacy)).status_code == 404
    with sessions() as db:
        assert db.get(NotificationGrant, legacy).status == "accepted"
        assert db.get(NotificationGrant, pending).status == "pending"
        assert len(db.scalars(select(NotificationGrant)).all()) == 2


def test_legacy_grant_that_was_rejected_is_never_revived(reader):
    client, sessions, _ = reader
    legacy = client.post(PREPARE, json={"kind": "daily"}).json()["id"]
    legacy_path = f"/api/reader/notifications/grants/{legacy}"
    assert client.post(legacy_path, json={"result": "reject"}).status_code == 200
    assert client.post(CONFIRM, json=payload(legacy_grant_id=legacy)).status_code == 409
    with sessions() as db:
        assert db.get(NotificationGrant, legacy).status == "rejected"
        entries = db.scalars(select(AuditEntry).where(AuditEntry.action == "wechat.consent"))
        assert [entry.details for entry in entries] == [{"result": "reject"}]


def test_confirming_legacy_grant_already_consumed_does_not_restore_authorization(reader):
    client, sessions, _ = reader
    legacy = client.post(PREPARE, json={"kind": "daily"}).json()["id"]
    legacy_path = f"/api/reader/notifications/grants/{legacy}"
    assert client.post(legacy_path, json={"result": "accept"}).status_code == 200
    with sessions() as db:
        db.get(NotificationGrant, legacy).status = "consumed"
        db.commit()
    assert client.post(CONFIRM, json=payload(legacy_grant_id=legacy)).json() == {
        "id": legacy,
        "status": "accepted",
    }
    with sessions() as db:
        assert db.get(NotificationGrant, legacy).status == "consumed"
        assert len(db.scalars(select(NotificationGrant)).all()) == 1


def test_parallel_confirmation_requests_count_each_receipt_once(reader):
    client, sessions, _ = reader
    first = payload()
    second = payload()
    with ThreadPoolExecutor(max_workers=3) as pool:
        attempts = [pool.submit(client.post, CONFIRM, json=request) for request in (first, first, second)]
        primary, duplicate, separate = [attempt.result() for attempt in attempts]
    assert primary.status_code == duplicate.status_code == separate.status_code == 200
    assert primary.json() == duplicate.json()
    assert primary.json()["id"] != separate.json()["id"]
    with sessions() as db:
        assert len(db.scalars(select(NotificationGrant)).all()) == 2
        assert len(db.scalars(select(AuditEntry).where(AuditEntry.action == "wechat.consent")).all()) == 2


def test_same_receipt_submitted_by_two_accounts_is_saved_once(reader, monkeypatch):
    reader_client, sessions, _ = reader
    barrier = Barrier(2, timeout=5)

    def lookup_templates():
        barrier.wait()
        return {"daily": {"id": TEMPLATE_ID}}

    monkeypatch.setattr(notifications, "templates", lookup_templates)
    with TestClient(app) as admin_client:
        sign_in(admin_client, "admin")
        request = payload()
        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [
                pool.submit(client.post, CONFIRM, json=request) for client in (reader_client, admin_client)
            ]
            responses = [attempt.result() for attempt in attempts]
    assert sorted(response.status_code for response in responses) == [200, 409]
    with sessions() as db:
        grant = db.scalars(select(NotificationGrant)).one()
        entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "wechat.consent")).one()
        assert entry.target_id == grant.id
        assert entry.member_id == grant.member_id
