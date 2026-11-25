from datetime import timedelta, timezone

import pytest
from sqlalchemy import func, select

from app import automatic_publication as auto, digests, generation
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    EditorialReviewTask,
    Member,
    now,
)
from test_automatic_publication import enable
from test_digests import published as source_fixture


@pytest.fixture
def published(parsed, monkeypatch):
    return source_fixture.__wrapped__(parsed, monkeypatch)


def make_daily(db, ids, day, *, interim=False):
    cutoff = digests.latest_cutoff(now(), "daily", digests.ScheduleConfig())
    start = cutoff - timedelta(days=1)
    end = cutoff - timedelta(minutes=10) if interim else cutoff
    assert day == cutoff.date().isoformat()
    member = db.get(Member, ids["admin"])
    issue, task = digests.create_issue(
        db, "daily", start, end, member, automatic=True, edition="interim" if interim else "scheduled"
    )
    if interim and task:
        digests.audit(db, member, "digest.catchup_created", "daily-catchup-" + day, {"issue_id": issue.id})
        db.flush()
    return issue, task


def test_published_cards_need_no_model_and_repeated_ticks_are_idempotent(published, monkeypatch):
    _, sessions, ids, article_id, day = published
    monkeypatch.setattr(digests.settings, "generation_enabled", False)
    with sessions() as db:
        enable(db, now() - timedelta(days=8))
        issue, task = make_daily(db, ids, day)
        assert task.status == "succeeded" and task.provider == "local" and not task.usage
        theme = digests.latest_version(db, issue).content["themes"][0]
        article = task.source_snapshot["articles"][0]["content"]
        assert theme["article_ids"] == [article_id]
        assert theme["reading"]["blocks"][0]["text"] == f"{article['source_date']} · {article['publisher']}"
        assert theme["reading"]["lead"] == article["summary"]["reading"]
        assert theme["insight"]["lead"] == article["summary"]["insight"]
        assert theme["insight"]["blocks"][0]["text"] == article["basis"]
        auto.enqueue_digests(db)
        assert db.scalar(select(func.count()).select_from(EditorialReviewTask)) == 0
        assert auto.publish_digests(db, now()) == [issue.id]
        assert make_daily(db, ids, day) == (issue, None)
        assert auto.publish_digests(db, now()) == []
        entry = db.scalar(select(AuditEntry).where(AuditEntry.action == "digest.publish"))
        assert entry.details["assembly_task_id"] == task.id and entry.details["review_mode"] == "automatic"
        assert entry.details["source_hash"] == task.source_hash and "review_task_id" not in entry.details


@pytest.mark.parametrize(
    "change,field",
    [
        ("equivalent", None),
        ("one_second", "window_start"),
        ("one_second", "window_end"),
        ("naive", "window_start"),
        ("malformed", "window_end"),
        ("non_string", "window_end"),
    ],
)
def test_daily_window_verification_after_database_reload(published, change, field):
    _, sessions, ids, _, day = published
    with sessions() as db:
        enable(db, now() - timedelta(days=8))
        issue, task = make_daily(db, ids, day, interim=True)
        # 历史补刊以北京时间保存窗口，数据库在新会话中返回 UTC。
        frozen = {
            **task.source_snapshot,
            "window_start": issue.window_start.astimezone(digests.TZ).isoformat(),
            "window_end": issue.window_end.astimezone(digests.TZ).isoformat(),
        }
        if field:
            original = getattr(issue, field)
            frozen[field] = {
                "one_second": (original + timedelta(seconds=1)).isoformat(),
                "naive": original.replace(tzinfo=None).isoformat(),
                "malformed": "invalid-timestamp",
                "non_string": 12,
            }[change]
        task.source_snapshot = frozen
        task.source_hash = generation.prompt_hash(generation.serialize(frozen))
        iid, tid = issue.id, task.id
        db.commit()
    with sessions() as db:
        issue = db.get(DigestIssue, iid)
        assert issue.window_start.tzinfo == timezone.utc
        assert db.get(DigestTask, tid).source_snapshot == frozen
        state = auto.digest_state(db, issue, digests.latest_version(db, issue))
        if change == "equivalent":
            assert state["ready"] and auto.publish_digests(db, now()) == [iid]
        else:
            assert not state["ready"] and auto.publish_digests(db, now()) == []
            assert issue.status == "draft"


@pytest.mark.parametrize("change", ["withdrawn", "new_version", "edited", "metadata", "held"])
def test_changed_daily_stays_unpublished(published, change):
    _, sessions, ids, article_id, day = published
    with sessions() as db:
        enable(db, now() - timedelta(days=8))
        issue, task = make_daily(db, ids, day)
        version = digests.latest_version(db, issue)
        article = db.get(Article, article_id)
        if change == "withdrawn":
            article.status = "withdrawn"
        elif change == "new_version":
            article.published_version += 1
        elif change == "edited":
            version.content = {**version.content, "lead": "不是冻结短版的判断"}
        elif change == "metadata":
            source = db.get(ArticleVersion, task.source_snapshot["articles"][0]["version_id"])
            source.content = {**source.content, "publisher": "其他机构"}
        else:
            issue.automatic_hold = True
        db.flush()
        assert not auto.digest_state(db, issue, version)["ready"]
        assert auto.publish_digests(db, now()) == [] and issue.status == "draft"


def test_overlap_uses_only_actual_publication_at_requested_time(published):
    _, sessions, ids, article_id, day = published
    with sessions() as db:
        enable(db, now() - timedelta(days=8))
        interim, _ = make_daily(db, ids, day, interim=True)
        assert auto.publish_digests(db, now()) == [interim.id]
        publication = db.scalar(select(AuditEntry).where(AuditEntry.action == "digest.publish"))
        publication.created_at -= timedelta(minutes=5)
        db.flush()
        issue, task = make_daily(db, ids, day)
        assert task.status == "empty" and issue.status == "empty"
        assert task.source_snapshot["excluded"][0]["id"] == article_id
        assert (
            digests.published_daily_events(db, issue, as_of=publication.created_at - timedelta(seconds=1))
            == set()
        )
        interim.status = "withdrawn"
        digests.audit(db, db.get(Member, ids["admin"]), "digest.withdraw", interim.id)
        db.flush()
        event = db.get(Article, article_id).event_id
        assert digests.published_daily_events(
            db, issue, as_of=publication.created_at + timedelta(seconds=1)
        ) == {event}
        assert digests.published_daily_events(db, issue) == set()
        assert digests.published_daily_events(db, issue, as_of=now()) == set()
        assert db.scalar(select(func.count()).select_from(DigestTask)) == 2


def test_duplicate_detected_again_if_two_editions_freeze_before_publication(published):
    _, sessions, ids, _, day = published
    with sessions() as db:
        enable(db, now() - timedelta(days=8))
        interim, _ = make_daily(db, ids, day, interim=True)
        issue, _ = make_daily(db, ids, day)
        assert auto.publish_digests(db, now()) == [interim.id]
        assert db.get(DigestIssue, issue.id).status == "draft"
        assert "同一事件" in auto.digest_state(db, issue, digests.latest_version(db, issue))["reason"]


def test_conflicting_known_primary_publication_date_blocks_weekly():
    article = {
        "content": {"source_date": "2026-11-17", "title": "产品公告"},
        "sources": [{"document_version_id": "doc", "source_date": "2026-11-10"}],
    }
    with pytest.raises(auto.GenerationFailure, match="发布日期不符"):
        auto.verify_primary_date(article)
