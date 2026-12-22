from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app import digest_worker, digests
from app.config import settings
from app.generation import MORNING_FALLBACK_LABEL
from app.models import Article, AuditEntry, DigestIssue, DigestTask, GenerationTask, Member, PublicationPolicy
from conftest import full_content


DAY = datetime(2026, 11, 26, 8, 30, tzinfo=digests.TZ)


def publish_at(parsed, slug, at, *, age=1, fallback=False):
    client, sessions, ids, document, evidence = parsed
    body = full_content(evidence["id"])
    body["source_date"] = (at.date() - timedelta(days=age)).isoformat()
    result = client.post("/api/admin/articles", json={"event_key": slug, "content": body})
    assert result.status_code == 201, result.text
    result = result.json()
    article_id = result["id"]
    result = client.post(
        f"/api/admin/articles/{article_id}/publish",
        json={"expected_revision": result["revision"], "evidence_reviewed": True},
    )
    assert result.status_code == 200, result.text
    with sessions() as db:
        db.get(Article, article_id).first_published_at = at
        audit = db.scalar(
            select(AuditEntry).where(
                AuditEntry.action == "article.publish", AuditEntry.target_id == article_id
            )
        )
        audit.created_at = at
        if fallback:
            db.add(
                GenerationTask(
                    document_version_id=document["id"],
                    requested_by=ids["admin"],
                    request_key=slug,
                    status="succeeded",
                    model="test-model",
                    reasoning_effort="none",
                    prompt_version="test",
                    source_hash="test",
                    source_snapshot={"morning_fallback": "晨间补位"},
                    prompt_hash="test",
                    prompt="",
                    output_schema={},
                    article_id=article_id,
                )
            )
        db.commit()
    return article_id


@pytest.mark.parametrize("regular_later", [True, False], ids=["late-regular", "evening-fallback-only"])
def test_catchup_waits_for_eligible_regular_source_or_publication_close(parsed, monkeypatch, regular_later):
    _, sessions, ids, _, _ = parsed
    monkeypatch.setattr(settings, "digest_daily_automatic_limit", 2)
    config = digests.ScheduleConfig()
    at = DAY.replace(hour=10)
    monkeypatch.setattr(digest_worker, "now", lambda: at)
    with sessions() as db:
        db.add(
            PublicationPolicy(id="team", automatic_enabled=True, automatic_start_at=DAY - timedelta(days=1))
        )
        db.commit()

    expired_id = publish_at(parsed, "expired-source", DAY + timedelta(minutes=15), age=8)
    with sessions() as db:
        member = db.get(Member, ids["admin"])
        digest_worker.catchup_daily(db, None, member, config)
        assert db.scalar(select(func.count()).select_from(DigestIssue)) == 0

    fallback_id = publish_at(parsed, "fallback-with-edited-basis", DAY + timedelta(hours=1), fallback=True)
    with sessions() as db:
        member = db.get(Member, ids["admin"])
        digest_worker.catchup_daily(db, None, member, config)
        assert db.scalar(select(func.count()).select_from(DigestIssue)) == 0
        assert db.scalar(select(func.count()).select_from(DigestTask)) == 0
        assert db.scalar(select(func.count()).where(AuditEntry.action == "digest.catchup_created")) == 0

    expected_sources = {fallback_id: True}
    if regular_later:
        regular_id = publish_at(parsed, "late-regular-source", DAY.replace(hour=14))
        expected_sources[regular_id] = False
        at = DAY.replace(hour=15)
    else:
        at = DAY.replace(hour=19, minute=59, second=59)
        with sessions() as db:
            digest_worker.catchup_daily(db, None, db.get(Member, ids["admin"]), config)
            assert db.scalar(select(func.count()).select_from(DigestIssue)) == 0
        at = DAY.replace(hour=20, minute=0)

    with sessions() as db:
        member = db.get(Member, ids["admin"])
        digest_worker.catchup_daily(db, None, member, config)
        db.commit()
        issue = db.scalars(select(DigestIssue)).one()
        task = db.scalars(select(DigestTask)).one()
        assert issue.edition == "interim" and issue.window_start == DAY and issue.window_end == at
        assert task.status == "succeeded"
        selected = task.source_snapshot["articles"]
        assert {article["id"]: article["morning_fallback"] for article in selected} == expected_sources
        assert all(not article["content"]["basis"].startswith(MORNING_FALLBACK_LABEL) for article in selected)
        assert digests.only_morning_fallback(selected) is not regular_later
        assert [article["id"] for article in task.source_snapshot["excluded"]] == [expired_id]
        version = digests.latest_version(db, issue)
        assert {theme["article_ids"][0] for theme in version.content["themes"]} == set(expected_sources)
        at = DAY.replace(hour=21)
        digest_worker.catchup_daily(db, None, member, config)
        assert db.scalar(select(func.count()).select_from(DigestIssue)) == 1
        assert db.scalar(select(func.count()).where(AuditEntry.action == "digest.catchup_created")) == 1


def test_catchup_does_not_consume_the_day_if_all_events_were_published_in_an_overlapping_issue(
    parsed, monkeypatch
):
    _, sessions, ids, _, _ = parsed
    config = digests.ScheduleConfig()
    at = DAY.replace(hour=20, minute=0)
    monkeypatch.setattr(digest_worker, "now", lambda: at)
    monkeypatch.setattr(settings, "digest_daily_automatic_limit", 2)
    article_id = publish_at(parsed, "already-covered", DAY + timedelta(minutes=15))
    with sessions() as db:
        db.add(
            PublicationPolicy(id="team", automatic_enabled=True, automatic_start_at=DAY - timedelta(days=1))
        )
        member = db.get(Member, ids["admin"])
        issue, task = digests.create_issue(
            db, "daily", DAY - timedelta(days=1), DAY + timedelta(minutes=30), member, automatic=True
        )
        assert [article["id"] for article in task.source_snapshot["articles"]] == [article_id]
        issue.status = "published"
        issue.published_version = digests.latest_version(db, issue).number
        db.commit()
        digest_worker.catchup_daily(db, None, member, config)
        assert db.scalars(select(DigestIssue.id)).all() == [issue.id]
        assert db.scalar(select(func.count()).where(AuditEntry.action == "digest.catchup_created")) == 0


def test_morning_fallback_recognizes_legacy_snapshots():
    legacy = {"content": {"basis": MORNING_FALLBACK_LABEL + "原文说明"}}
    assert digests.only_morning_fallback([legacy])
    assert not digests.only_morning_fallback([])
    assert not digests.only_morning_fallback([legacy, {"content": {"basis": "原文说明"}}])


def test_automatic_daily_age_limit_preserves_manual_and_weekly_selection(parsed, monkeypatch):
    _, sessions, ids, _, _ = parsed
    monkeypatch.setattr(settings, "generation_enabled", True)
    published_at = DAY - timedelta(hours=2)
    recent_id = publish_at(parsed, "day-seven", published_at, age=7)
    older_id = publish_at(parsed, "day-eight", published_at, age=8)
    start, end = DAY - timedelta(days=1), DAY.replace(hour=7).astimezone(timezone.utc)

    with sessions() as db:
        member = db.get(Member, ids["admin"])
        issue, daily = digests.create_issue(db, "daily", start, end, member, automatic=True)
        assert daily.status == "succeeded"
        assert issue.window_end.date() != issue.window_end.astimezone(digests.TZ).date()
        assert [article["id"] for article in daily.source_snapshot["articles"]] == [recent_id]
        exclusion = daily.source_snapshot["excluded"][0]
        assert exclusion["id"] == older_id and "7 天" in exclusion["reason"]
        assert digests.latest_version(db, issue).content["themes"][0]["article_ids"] == [recent_id]

        _, manual = digests.create_issue(db, "daily", start, DAY, member, edition="interim")
        _, weekly = digests.create_issue(db, "weekly", start, end, member, automatic=True)
        for task in (manual, weekly):
            assert {article["id"] for article in task.source_snapshot["articles"]} == {recent_id, older_id}
        assert db.get(Article, older_id).status == "published"


@pytest.mark.parametrize(
    "content", [{}, {"source_date": None}, {"source_date": "非法日期"}, {"source_date": "2026-11-27"}]
)
def test_daily_source_recency_rejects_unknown_or_future_original_date(content):
    assert not digests.daily_source_is_recent({"content": content}, DAY)
