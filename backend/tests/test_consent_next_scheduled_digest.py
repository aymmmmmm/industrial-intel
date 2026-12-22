from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from app import notifications
from app.models import DigestIssue, Notification, NotificationGrant
from conftest import sign_in
from test_morning_reader_impact import FRIDAY_CUTOFF, publish_article, run_digest_cycle
from test_morning_reader_impact import timeline, wechat  # noqa: F401


def test_friday_receipt_not_delivered_to_old_issue_and_sends_monday_once(timeline, wechat):  # noqa: F811
    client = timeline.client
    assert run_digest_cycle(timeline, FRIDAY_CUTOFF + timedelta(minutes=15)) == []
    sign_in(client, "reader")
    payload = {"kind": "daily", "template_id": "test-daily-template", "receipt_id": str(uuid4())}
    path = "/api/reader/notifications/confirm"
    saved = client.post(path, json=payload).raise_for_status().json()
    assert saved["status"] == "accepted"
    assert client.post(path, json=payload).raise_for_status().json() == saved
    info = client.get("/api/reader/notifications").raise_for_status().json()
    assert info["grants"]["daily"] == 1
    notifications.tick.run()
    assert wechat == []

    sign_in(client)
    publish_article(timeline, FRIDAY_CUTOFF + timedelta(hours=6), adjacent=False)
    monday = FRIDAY_CUTOFF + timedelta(days=3)
    (issue_id,) = run_digest_cycle(timeline, monday + timedelta(minutes=1))
    notifications.tick.run()
    notifications.tick.run()
    assert wechat == [f"pages/report/index?id={issue_id}"]
    with timeline.sessions() as db:
        issue = db.get(DigestIssue, issue_id)
        item = db.scalar(select(Notification).where(Notification.target_id == issue_id))
        assert issue.edition == "scheduled"
        assert (item.status, item.attempts, item.grant_id) == ("sent", 1, saved["id"])
        assert db.get(NotificationGrant, saved["id"]).status == "consumed"
