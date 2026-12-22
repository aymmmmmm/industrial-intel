from copy import deepcopy
from datetime import timedelta
import json

import pytest
from sqlalchemy import select
from app import content, content_recovery as recovery, digest_worker, digests, generation, automatic_publication as auto
from app.codex_provider import GenerationFailure
from app.config import settings
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    DigestSchedule,
    GenerationTask,
    Member,
    PublicationReview,
    RevisionCandidate,
    now,
)
from test_automatic_publication import published, pass_article, enable  # noqa: F401
from test_generation import output, request
from test_publication import setup, create, AT


def test_saved_article_replay_checks_frozen_request_and_is_idempotent(parsed, monkeypatch):
    client, sessions, _, document, _ = parsed
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr("app.worker.dispatch_generation", lambda _: True)
    task_id = client.post("/api/admin/generations", json=request(document)).json()["id"]
    with sessions() as db:
        task = db.get(GenerationTask, task_id)
        task.attempts, task.status, task.error_code = 1, "failed", "invalid_reference"
        directory = generation.prepare_run(task)
        raw = output(document)
        raw["evidence"].append({**raw["evidence"][0], "key": "extra"})
        (directory / "response.json").write_text(json.dumps(raw))
        request_file = directory / "request.json"
        saved_request = request_file.read_text()
        request_file.write_text("{}")
        db.commit()
        with pytest.raises(GenerationFailure, match="冻结信息"):
            recovery.replay_saved_article(db, task_id)
        assert not task.article_id
        request_file.write_text(saved_request)
        article = recovery.replay_saved_article(db, task_id)
        db.commit()
        assert article.status == "draft" and article.published_version is None
        assert task.attempts == 1 and task.status == "succeeded"
        assert task.validation["local_recovery"] == {"omitted_evidence_keys": ["extra"]}
        assert recovery.replay_saved_article(db, task_id).id == article.id
        assert len(list(db.scalars(select(AuditEntry).where(AuditEntry.action == "generation.saved_output_replayed")))) == 1


def test_repair_is_bounded_preserves_version_and_requires_fresh_review(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    article = create(client, evidence, "needs-repair", approve=False)
    monkeypatch.setattr(recovery, "now", lambda: AT.replace(hour=12))
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        check = pass_article(db, article["id"])
        check.result = dict(check.result, issues=[{"explanation": "限定工况", "claim": "需限制"}])
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        task = db.scalar(
            select(GenerationTask).where(GenerationTask.request_key == "auto-repair-" + article["id"])
        )
        assert task and "限定工况" in task.prompt
        candidate = db.get(RevisionCandidate, task.id)
        candidate.content = deepcopy(check.source_snapshot["article"])
        task.status = "succeeded"
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        obj = db.get(Article, article["id"])
        assert obj.status == "draft"
        assert candidate.applied_version == 2 and content.latest_version(db, obj).number == 2
        assert db.get(
            ArticleVersion,
            db.scalar(
                select(ArticleVersion.id).where(
                    ArticleVersion.article_id == obj.id, ArticleVersion.number == 1
                )
            ),
        )
        assert (
            auto.article_review(db, obj, content.latest_version(db, obj), None).automatic_error
            == "等待自动检查"
        )
        recovery.recover_articles(db)
        assert len(list(db.scalars(select(GenerationTask)))) == 1

        # A new independent check found a remaining issue in the revision we actually applied.
        fresh = pass_article(db, article["id"])
        fresh.result = dict(fresh.result, issues=[{"explanation": "仍需区分模拟与现场数据"}])
        first_request = db.scalar(select(AuditEntry).where(AuditEntry.action == "article.repair_requested"))
        first_request.created_at = AT.replace(hour=9)
        db.commit()
        recovery.recover_articles(db)
        assert len(list(db.scalars(select(GenerationTask)))) == 1
        first_request.created_at -= timedelta(days=1)
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        followup = db.scalar(select(GenerationTask).where(GenerationTask.id != task.id))
        assert followup and "仍需区分模拟与现场数据" in followup.prompt
        assert '"existing_evidence"' in followup.prompt and "400 Hz" in followup.prompt
        recovery.recover_articles(db)
        assert len(list(db.scalars(select(GenerationTask)))) == 2


def test_repair_respects_human_hold(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    article = create(client, evidence, "held", approve=False)
    monkeypatch.setattr(recovery, "now", lambda: AT.replace(hour=12))
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        check = pass_article(db, article["id"])
        check.result = dict(check.result, issues=[{"explanation": "限定工况"}])
        db.add(
            PublicationReview(
                article_id=article["id"],
                version=1,
                relevance="direct",
                decision="hold",
                note="人工暂停",
                reviewed_by=check.requested_by,
            )
        )
        db.commit()
        recovery.recover_articles(db)
        assert not db.scalar(select(GenerationTask))


def test_late_articles_create_one_automatic_interim(published, monkeypatch):  # noqa: F811
    _, sessions, ids, aid, _ = published
    with sessions() as db:
        at = digests.latest_cutoff(now(), "daily", digests.ScheduleConfig()) + timedelta(hours=2)
        while at.weekday() >= 5:
            at += timedelta(days=1)
        monkeypatch.setattr(digest_worker, "now", lambda: at)
        monkeypatch.setattr(digests, "now", lambda: at)
        enable(db, at - timedelta(days=1))
        article = db.get(Article, aid)
        article.first_published_at = at - timedelta(minutes=1)
        entry = db.scalar(select(AuditEntry).where(AuditEntry.action == "article.publish"))
        entry.created_at = article.first_published_at
        cfg = digests.ScheduleConfig()
        schedule = DigestSchedule(
            id="team",
            enabled=True,
            requested_by=ids["admin"],
            config=cfg.model_dump(),
            next_daily=at + timedelta(days=1),
            next_weekly=at + timedelta(days=7),
        )
        db.add(schedule)
        db.commit()
        digest_worker.catchup_daily(db, schedule, db.get(Member, ids["admin"]), cfg)
        db.commit()
        digest_worker.catchup_daily(db, schedule, db.get(Member, ids["admin"]), cfg)
        issues = list(db.scalars(select(DigestIssue)))
        assert len(issues) == 1 and issues[0].edition == "interim" and issues[0].window_end == at
        task = db.scalar(select(DigestTask))
        assert task.automatic and len(task.source_snapshot["articles"]) == 1


def test_daily_repair_budget_is_three_and_repeated_tick_is_idempotent(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    articles = [create(client, evidence, f"budget-{i}", approve=False) for i in range(4)]
    monkeypatch.setattr(recovery, "now", lambda: AT.replace(hour=12))
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        for article in articles:
            check = pass_article(db, article["id"])
            check.result = dict(check.result, issues=[{"explanation": "缺少样本限定"}])
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        tasks = list(db.scalars(select(GenerationTask)))
        assert len(tasks) == 3
        assert len(db.info["repair_dispatch"]) == 3


@pytest.mark.parametrize("two_new_drafts", [False, True])
def test_morning_repair_slots_wait_for_new_drafts_then_release(parsed, monkeypatch, two_new_drafts):
    client, sessions, evidence = setup(parsed)
    midnight = AT.replace(hour=0)
    clock = midnight
    monkeypatch.setattr(recovery, "now", lambda: clock)
    with sessions() as db:
        enable(db, midnight - timedelta(days=2))

        def checked_draft(slug, created, relevance="direct", issues=1):
            aid = create(client, evidence, slug, approve=False)["id"]
            db.get(Article, aid).created_at = created
            check = pass_article(db, aid)
            check.result = dict(check.result, relevance=relevance, issues=[{"explanation": slug}] * issues)
            db.commit()
            return aid

        def requested():
            recovery.recover_articles(db)
            db.commit()
            return set(
                db.scalars(
                    select(AuditEntry.target_id).where(AuditEntry.action == "article.repair_requested")
                )
            )

        yesterday = midnight - timedelta(hours=2)
        first = checked_draft("old-one-issue", yesterday)
        second = checked_draft("old-two-issues", yesterday, issues=2)
        checked_draft("old-three-issues", yesterday, issues=3)
        assert requested() == {first}
        assert requested() == {first}

        clock = midnight + timedelta(minutes=15)
        checked_draft("new-adjacent", clock, relevance="adjacent")
        assert requested() == {first}
        today = checked_draft("new-direct", clock)
        before_release = {first, today}
        if two_new_drafts:
            before_release.add(checked_draft("second-new-direct", clock, issues=2))
        assert requested() == before_release
        clock = midnight.replace(hour=6, minute=59)
        assert requested() == before_release
        clock = midnight.replace(hour=7)
        after_release = before_release if two_new_drafts else before_release | {second}
        assert requested() == after_release
        assert requested() == after_release
