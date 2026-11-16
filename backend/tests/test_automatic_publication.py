from copy import deepcopy
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import auxiliary_review as aux, automatic_publication as auto, publication as pub
from app import digests
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    DigestVersion,
    EditorialReviewTask,
    Evidence,
    Member,
    PublicationPolicy,
    PublicationReview,
    now,
)
from test_publication import AT, create as create_article, setup
from test_digests import published as _published, create, execute
from conftest import sign_in


@pytest.fixture
def published(parsed, monkeypatch):
    return _published.__wrapped__(parsed, monkeypatch)


def enable(db, start):
    p = db.get(PublicationPolicy, "team")
    if not p:
        p = PublicationPolicy(id="team", enabled=True)
        db.add(p)
    p.automatic_enabled, p.automatic_start_at = True, start
    db.commit()


def clean_result(source):
    return {
        "summary": "逐项核对未发现具体问题",
        "relevance": "direct",
        "relevance_reason": "属于振动监测分析",
        "reviewed_documents": [d["document_version_id"] for d in source["documents"]],
        "reviewed_articles": [a["id"] for a in source.get("digest_sources", {}).get("articles", [])],
        "issues": [],
    }


def pass_article(db, aid):
    a = db.get(Article, aid)
    v = pub.latest_version(db, a)
    t = EditorialReviewTask(
        article_id=aid,
        version=v.number,
        requested_by=v.author_id,
        provider="codex",
        model="test",
        reasoning_effort="low",
        source_snapshot=aux.snapshot(db, a, v),
        prompt="test",
        output_schema={},
        status="succeeded",
        finished_at=now(),
    )
    t.result = clean_result(t.source_snapshot)
    db.add(t)
    db.commit()
    return t


def test_article_auto_queues_without_human_approval_and_obeys_cap(parsed):
    client, sessions, evidence = setup(parsed)
    articles = [create_article(client, evidence, f"auto-{i}", approve=False) for i in range(4)]
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        for a in articles:
            pass_article(db, a["id"])
        assert len(pub.execute(db, AT)["published"]) == 3
        db.commit()
        assert pub.execute(db, AT)["published"] == []
        assert not list(db.scalars(select(PublicationReview)))
        entries = list(db.scalars(select(AuditEntry).where(AuditEntry.action == "article.publish")))
        assert len(entries) == 3
        assert all(
            e.details["review_mode"] == "automatic" and not e.details["evidence_reviewed"] for e in entries
        )
        assert all(e.details["review_task_id"] for e in entries)
        assert len(pub.execute(db, AT + timedelta(days=1))["published"]) == 1


@pytest.mark.parametrize(
    "case", ["hold", "warning", "stale", "unknown", "source", "historical", "disabled", "inactive"]
)
def test_article_exceptions_never_auto_publish(parsed, case):
    client, sessions, evidence = setup(parsed)
    article = create_article(client, evidence, case, approve=False)
    with sessions() as db:
        enable(db, AT - timedelta(days=1))
        check = pass_article(db, article["id"])
        a = db.get(Article, article["id"])
        v = pub.latest_version(db, a)
        if case == "hold":
            db.add(
                PublicationReview(
                    article_id=a.id,
                    version=0,
                    relevance="direct",
                    decision="hold",
                    note="人工暂缓",
                    reviewed_by=v.author_id,
                )
            )
        elif case == "warning":
            result = deepcopy(check.result)
            doc = check.source_snapshot["documents"][0]
            result["issues"] = [
                {
                    "severity": "warning",
                    "section": "insight",
                    "claim": v.content["insight"]["lead"],
                    "explanation": "条件不明确",
                    "suggested_change": "补充限制",
                    "evidence": [
                        {
                            "document_version_id": doc["document_version_id"],
                            "block_id": doc["blocks"][0]["id"],
                            "quote": doc["blocks"][0]["text"],
                        }
                    ],
                }
            ]
            check.result = result
        elif case == "stale":
            db.add(ArticleVersion(article_id=a.id, number=2, content=v.content, author_id=v.author_id))
        elif case == "unknown":
            check.result = dict(check.result, relevance="unknown")
        elif case == "source":
            db.get(Evidence, evidence).conditions = "修改后的证据条件"
        elif case == "historical":
            db.get(PublicationPolicy, "team").automatic_start_at = now() + timedelta(seconds=10)
        elif case == "disabled":
            db.get(PublicationPolicy, "team").automatic_enabled = False
        elif case == "inactive":
            db.get(Member, check.requested_by).active = False
        db.commit()
        assert not pub.execute(db, AT)["published"]
        assert db.get(Article, a.id).status == "draft"


def ready_digest(published, monkeypatch, kind="daily"):
    client, sessions, ids, aid, _ = published
    issue = create(published)
    execute(published, issue, monkeypatch)
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        obj.kind = kind
        task = db.get(DigestTask, issue["task"]["id"])
        task.automatic = True
        enable(db, obj.window_end - timedelta(hours=1))
        auto.enqueue_digests(db)
        db.commit()
        check = db.scalar(select(EditorialReviewTask).where(EditorialReviewTask.digest_id == obj.id))
        assert check is not None
        cid = check.id
    return issue, cid


def pass_digest(sessions, cid, monkeypatch):
    def model(binary, directory, *_):
        import json

        source = json.loads((directory / "source.json").read_text())
        assert source["digest_sources"]["articles"] and source["documents"]
        assert source["documents"][0]["coverage"] == "cited_blocks"
        return clean_result(source), {"input_tokens": 100}

    monkeypatch.setattr(aux, "run_codex", model)
    aux.run_review.run(cid)
    with sessions() as db:
        assert db.get(EditorialReviewTask, cid).status == "succeeded"


@pytest.mark.parametrize("kind", ["daily", "weekly"])
def test_digest_generate_check_publish_and_no_duplicate_notification(published, monkeypatch, kind):
    client, sessions, _, aid, _ = published
    issue, cid = ready_digest(published, monkeypatch, kind)
    with sessions() as db:
        assert auto.publish_digests(db, now()) == []
    pass_digest(sessions, cid, monkeypatch)
    calls = []
    from app import notifications

    monkeypatch.setattr(notifications, "enqueue", lambda db, kind, iid: calls.append((kind, iid)))
    with sessions() as db:
        assert auto.publish_digests(db, now()) == [issue["id"]]
        db.commit()
        assert auto.publish_digests(db, now()) == []
        db.commit()
        audit = db.scalar(select(AuditEntry).where(AuditEntry.action == "digest.publish"))
        assert audit.details["review_task_id"] == cid and audit.details["review_mode"] == "automatic"
        assert not audit.details["evidence_reviewed"]
    assert calls == [(kind, issue["id"])]
    sign_in(client, "reader")
    assert client.get(f"/api/digests/{issue['id']}").status_code == 200


@pytest.mark.parametrize(
    "case",
    [
        "withdraw",
        "source_version",
        "edit",
        "hold",
        "failed",
        "missing_coverage",
        "generation_warning",
        "manual",
        "historical",
        "paused",
    ],
)
def test_digest_exceptions_remain_drafts(published, monkeypatch, case):
    client, sessions, ids, aid, _ = published
    issue, cid = ready_digest(published, monkeypatch)
    pass_digest(sessions, cid, monkeypatch)
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        check = db.get(EditorialReviewTask, cid)
        task = db.get(DigestTask, issue["task"]["id"])
        if case == "withdraw":
            db.get(Article, aid).status = "withdrawn"
        elif case == "source_version":
            db.get(Article, aid).published_version = 2
        elif case == "edit":
            version = digests.latest_version(db, obj)
            db.add(
                DigestVersion(
                    issue_id=obj.id,
                    number=2,
                    content=version.content,
                    task_id=task.id,
                    author_id=ids["admin"],
                )
            )
        elif case == "hold":
            obj.automatic_hold = True
        elif case == "failed":
            check.status, check.error = "failed", "模型输出截断"
        elif case == "missing_coverage":
            check.result = dict(check.result, reviewed_articles=[])
        elif case == "generation_warning":
            task.validation = dict(task.validation, generation_warnings=["口径待核对"])
        elif case == "manual":
            task.automatic = False
        elif case == "historical":
            db.get(PublicationPolicy, "team").automatic_start_at = now() + timedelta(seconds=1)
        elif case == "paused":
            db.get(PublicationPolicy, "team").automatic_enabled = False
        db.commit()
        assert auto.publish_digests(db, now()) == []
        state = auto.digest_state(db, obj, digests.latest_version(db, obj))
        assert state["reason"] and not state["ready"]
        assert obj.status == "draft"


def test_policy_is_admin_only_and_resume_keeps_start(admin):
    client, _, _ = admin
    first = client.put("/api/admin/publication/automatic", json={"enabled": True}).json()
    client.put("/api/admin/publication/automatic", json={"enabled": False})
    second = client.put("/api/admin/publication/automatic", json={"enabled": True}).json()
    assert first["start_at"] == second["start_at"]
    sign_in(client, "reader")
    assert client.put("/api/admin/publication/automatic", json={"enabled": False}).status_code == 403


def test_oversized_scheduled_digest_keeps_full_input_and_advances(published, monkeypatch):
    from app import digest_worker
    from app.models import DigestSchedule

    client, sessions, ids, aid, day = published
    end = digests.latest_cutoff(now(), "daily", digests.ScheduleConfig())
    monkeypatch.setattr(digest_worker, "dispatch", lambda _: True)
    monkeypatch.setattr(digest_worker, "now", lambda: end + timedelta(minutes=1))
    monkeypatch.setattr(digests, "now", lambda: end + timedelta(minutes=1))
    monkeypatch.setattr(digests.settings, "digest_max_source_chars", 10)
    with sessions() as db:
        db.add(
            DigestSchedule(
                id="team",
                enabled=True,
                requested_by=ids["admin"],
                config=digests.ScheduleConfig().model_dump(),
                next_daily=end,
                next_weekly=end + timedelta(days=7),
            )
        )
        db.commit()
    digest_worker.digest_tick.run()
    digest_worker.digest_tick.run()
    with sessions() as db:
        tasks = list(db.scalars(select(DigestTask)))
        assert len(tasks) == 1 and tasks[0].status == "failed"
        assert tasks[0].error_code == "source_too_long" and tasks[0].attempts == 0
        assert tasks[0].source_snapshot["articles"][0]["id"] == aid
        assert db.get(DigestSchedule, "team").next_daily > end


def test_postgres_digest_concurrent_publish_once(published, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _, sessions, _, _, _ = published
    with sessions() as db:
        if db.bind.dialect.name != "postgresql":
            pytest.skip("Requires PostgreSQL row locking")
    issue, cid = ready_digest(published, monkeypatch)
    pass_digest(sessions, cid, monkeypatch)
    barrier = Barrier(2)

    def run():
        with sessions() as db:
            barrier.wait(timeout=10)
            result = auto.publish_digests(db, now())
            db.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert sum(len(r) for r in results) == 1
    with sessions() as db:
        entries = list(
            db.scalars(
                select(AuditEntry).where(
                    AuditEntry.action == "digest.publish", AuditEntry.target_id == issue["id"]
                )
            )
        )
        assert len(entries) == 1


def test_digest_review_uses_larger_output_budget(published, monkeypatch):
    from app.config import settings
    import json

    _, sessions, _, _, _ = published
    _, cid = ready_digest(published, monkeypatch)
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        check.provider, check.model, check.reasoning_effort = (
            "deepseek",
            settings.deepseek_model,
            settings.deepseek_reasoning_effort,
        )
        db.commit()

    def model(directory, model, effort, timeout, key, budget):
        assert budget == settings.paper_output_tokens
        assert model == settings.deepseek_model and effort == settings.deepseek_reasoning_effort
        source = json.loads((directory / "source.json").read_text())
        return clean_result(source), {"input_tokens": 42000}

    monkeypatch.setattr(aux, "run_deepseek", model)
    aux.run_review.run(cid)
    with sessions() as db:
        assert db.get(EditorialReviewTask, cid).status == "succeeded"
