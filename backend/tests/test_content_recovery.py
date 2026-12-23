from copy import deepcopy
from datetime import timedelta

import pytest
from sqlalchemy import select
from app import (
    automatic_publication as auto,
    content,
    content_recovery as recovery,
    digest_worker,
    digests,
    publication,
)
from app.codex_provider import GenerationFailure
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    DigestSchedule,
    Evidence,
    GenerationTask,
    Member,
    PublicationReview,
    RevisionCandidate,
    now,
)
from test_automatic_publication import published, pass_article, enable  # noqa: F401
from test_publication import setup, create, AT


def repair_issue(check, explanation):
    evidence = check.source_snapshot["citations"][0]
    return {
        "severity": "warning",
        "section": "reading",
        "claim": check.source_snapshot["article"]["reading"]["lead"],
        "explanation": explanation,
        "suggested_change": explanation,
        "evidence": [{key: evidence[key] for key in ("document_version_id", "block_id", "quote")}],
    }


def test_repair_is_bounded_preserves_version_and_requires_fresh_review(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    article = create(client, evidence, "needs-repair", approve=False)
    monkeypatch.setattr(recovery, "now", lambda: AT.replace(hour=12))
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        check = pass_article(db, article["id"])
        check.result = dict(check.result, issues=[repair_issue(check, "限定工况")])
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        task = db.scalar(
            select(GenerationTask).where(GenerationTask.request_key == "auto-repair-" + article["id"])
        )
        assert task and "限定工况" in task.prompt
        candidate = db.get(RevisionCandidate, task.id)
        original = check.source_snapshot["article"]
        changed = deepcopy(original)
        changed["reading"]["lead"] = "转速匹配时识别了部分缺陷，但仍有漏检。"
        changed["reading"]["blocks"][0]["text"] = "未经审核要求的改写"
        changed["summary"]["reading"] = "未经审核要求的摘要改写"
        candidate.content = changed
        task.status = "succeeded"
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        obj = db.get(Article, article["id"])
        assert obj.status == "draft"
        assert candidate.applied_version == 2 and content.latest_version(db, obj).number == 2
        expected = deepcopy(original)
        expected["reading"]["lead"] = changed["reading"]["lead"]
        assert content.latest_version(db, obj).content == expected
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
        fresh.result = dict(fresh.result, issues=[repair_issue(fresh, "仍需区分模拟与现场数据")])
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
        check.result = dict(check.result, issues=[repair_issue(check, "限定工况")])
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


def test_daily_repair_budget_matches_drafts_and_repeated_tick_is_idempotent(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    articles = [create(client, evidence, f"budget-{i}", approve=False) for i in range(7)]
    monkeypatch.setattr(recovery, "now", lambda: AT.replace(hour=12))
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        for article in articles:
            check = pass_article(db, article["id"])
            check.result = dict(check.result, issues=[repair_issue(check, "缺少样本限定")])
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        tasks = list(db.scalars(select(GenerationTask)))
        assert len(tasks) == 6
        assert len(db.info["repair_dispatch"]) == 6


@pytest.mark.parametrize("two_new_drafts", [False, True])
def test_morning_repair_slots_wait_for_new_drafts_then_release(parsed, monkeypatch, two_new_drafts):
    client, sessions, evidence = setup(parsed)
    midnight = AT.replace(hour=0)
    clock = midnight
    monkeypatch.setattr(recovery, "now", lambda: clock)
    monkeypatch.setattr(recovery, "DAILY_REPAIRS", 3)
    with sessions() as db:
        enable(db, midnight - timedelta(days=2))

        def checked_draft(slug, created, relevance="direct", issues=1):
            aid = create(client, evidence, slug, approve=False)["id"]
            db.get(Article, aid).created_at = created
            check = pass_article(db, aid)
            check.result = dict(
                check.result, relevance=relevance, issues=[repair_issue(check, slug)] * issues
            )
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


def test_repair_only_uses_recent_sources_and_verified_reviews(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    valid = create(client, evidence, "fresh-review", age=7, approve=False)
    stale = create(client, evidence, "old-source", age=8, approve=False)
    outdated = create(client, evidence, "old-snapshot", approve=False)
    invalid = create(client, evidence, "invalid-review-quote", approve=False)
    in_progress = create(client, evidence, "review-running", approve=False)
    monkeypatch.setattr(recovery, "now", lambda: AT.replace(hour=12))
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        for article in (valid, stale, outdated, invalid, in_progress):
            check = pass_article(db, article["id"])
            issue = repair_issue(check, "限定工况")
            if article is outdated:
                check.source_snapshot = dict(check.source_snapshot, citations=[])
            elif article is invalid:
                issue["evidence"][0]["quote"] = "原文中不存在的摘录"
            elif article is in_progress:
                check.status = "processing"
            check.result = dict(check.result, issues=[issue])
        db.commit()
        recovery.recover_articles(db)
        db.commit()
        requests = list(db.scalars(select(AuditEntry).where(AuditEntry.action == "article.repair_requested")))
        assert [entry.target_id for entry in requests] == [valid["id"]]


def test_repair_requires_a_meaningful_target_change_and_valid_excerpts(parsed):
    client, sessions, evidence = setup(parsed)
    article = create(client, evidence, "targeted-repair", approve=False)
    with sessions() as db:
        check = pass_article(db, article["id"])
        source = check.source_snapshot
        original = source["article"]
        proposal = deepcopy(original)
        paragraph = proposal["reading"]["blocks"][0]
        source_quote = source["citations"][0]
        duplicate = Evidence(
            **{key: value for key, value in source_quote.items() if key != "id"},
            created_by=check.requested_by,
        )
        db.add(duplicate)
        db.flush()
        paragraph["evidence_ids"] = [duplicate.id]
        proposal["summary"]["reading"] = "没有在审核中提出的修改。"
        targets = [("reading", "blocks", 0)]
        assert recovery.repaired_body(db, original, proposal, source, targets) is None
        duplicate.quote = "无法在原文中找到的句子"
        with pytest.raises(GenerationFailure, match="连续摘录"):
            recovery.repaired_body(db, original, proposal, source, targets)


@pytest.mark.parametrize(
    "case,released",
    [
        ("new_warning", True),
        ("blocking", False),
        ("fact", False),
        ("unclassified", False),
        ("repeated", False),
        ("rewritten", False),
        ("mixed", False),
        ("manual_edit", False),
    ],
)
def test_only_new_warnings_on_unchanged_text_are_released_after_repair(parsed, monkeypatch, case, released):
    client, sessions, evidence = setup(parsed)
    article = create(client, evidence, "released-" + case, approve=False)
    clock = AT.replace(hour=12)
    monkeypatch.setattr(recovery, "now", lambda: clock)
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        first = pass_article(db, article["id"])
        first.result = dict(first.result, issues=[repair_issue(first, "限定工况")])
        db.commit()
        recovery.recover_articles(db)
        task = db.scalar(select(GenerationTask))
        changed = deepcopy(first.source_snapshot["article"])
        changed["reading"]["lead"] = "转速匹配时识别了部分缺陷，但仍有漏检。"
        db.get(RevisionCandidate, task.id).content = changed
        task.status = "succeeded"
        db.commit()
        recovery.recover_articles(db)
        obj = db.get(Article, article["id"])
        if case == "manual_edit":
            for entry in db.scalars(select(AuditEntry).where(AuditEntry.action == "article.candidate_applied")):
                entry.details = {"version": 2}
        db.commit()

        check = pass_article(db, article["id"])
        body = check.source_snapshot["article"]
        unchanged = dict(repair_issue(check, "补充样本范围"), claim=body["reading"]["blocks"][0]["text"], kind="wording")
        rewritten = repair_issue(check, "漏检比例不明确")
        issues = {
            "blocking": [dict(unchanged, severity="blocking")],
            "fact": [dict(unchanged, kind="fact")],
            "unclassified": [{k: v for k, v in unchanged.items() if k != "kind"}],
            "repeated": [unchanged],
            "rewritten": [rewritten],
            "mixed": [unchanged, rewritten],
        }.get(case, [unchanged])
        if case == "repeated":
            earlier = dict(repair_issue(first, "样本范围"), claim=unchanged["claim"][:8])
            first.result = dict(first.result, issues=[*first.result["issues"], earlier])
        check.result = dict(check.result, issues=issues)
        for entry in db.scalars(select(AuditEntry).where(AuditEntry.action == "article.repair_requested")):
            entry.created_at = clock - timedelta(days=1)
        db.commit()

        version = content.latest_version(db, obj)
        review = auto.article_review(db, obj, version, None)
        assert (review.decision == "automatic") is released
        recovery.recover_articles(db)
        # 可以发布的稿件不再请求修订；仍被拦截的自动修订稿可以继续修订。
        if case != "manual_edit":
            assert len(list(db.scalars(select(GenerationTask)))) == (1 if released else 2)
        published_ids = publication.execute(db, AT)["published"]
        assert (article["id"] in published_ids) is released
        if released:
            assert "补充样本范围" in review.note
            entry = db.scalar(select(AuditEntry).where(AuditEntry.action == "article.scheduled_publish"))
            assert entry.details["accepted_warnings"] == 1
