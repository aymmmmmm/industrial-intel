from copy import deepcopy
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import auxiliary_review as aux, automatic_publication as auto, publication as pub
from app import digests, generation
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    DigestVersion,
    DocumentVersion,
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


def ready_digest(published, monkeypatch, kind="daily", generation_warnings=()):
    client, sessions, ids, aid, _ = published
    issue = create(published)

    def add_warnings(output):
        output["warnings"] = list(generation_warnings)

    execute(published, issue, monkeypatch, mutation=add_warnings)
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


def pass_digest(sessions, cid, monkeypatch, generation_warnings=()):
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        kind = db.get(DigestIssue, check.digest_id).kind

    def model(binary, directory, *_):
        import json

        source = json.loads((directory / "source.json").read_text())
        assert source["digest_sources"]["articles"] and source["documents"]
        expected_coverage = {"webpage"} if kind == "daily" else {"cited_blocks", "all_blocks"}
        assert source["documents"][0]["coverage"] in expected_coverage
        assert source.get("generation_warnings", []) == list(generation_warnings)
        if generation_warnings:
            assert "正文已准确交代" in (directory / "prompt.txt").read_text()
        return clean_result(source), {"input_tokens": 100}

    monkeypatch.setattr("app.model_provider.run_codex", model)
    aux.run_review.run(cid)
    with sessions() as db:
        assert db.get(EditorialReviewTask, cid).status == "succeeded"


def test_daily_check_includes_uncited_original_blocks(published, monkeypatch):
    _, sessions, _, _, _ = published
    issue, cid = ready_digest(published, monkeypatch)
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        doc_id = check.source_snapshot["documents"][0]["document_version_id"]
        doc = db.get(DocumentVersion, doc_id)
        block = {"id": "uncited-method", "text": "Original method conditions."}
        doc.blocks = [*doc.blocks, block]
        db.flush()
        obj = db.get(DigestIssue, issue["id"])
        source = auto.digest_snapshot(db, obj, digests.latest_version(db, obj))
        assert block in source["documents"][0]["blocks"]
        assert source["digest_sources"] == check.source_snapshot["digest_sources"]


def test_daily_repair_requires_matching_audit_and_fresh_check(published, monkeypatch):
    _, sessions, ids, _, _ = published
    issue, cid = ready_digest(published, monkeypatch)
    pass_digest(sessions, cid, monkeypatch)
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        old = digests.latest_version(db, obj)
        task = db.get(DigestTask, old.task_id)
        member = db.get(Member, ids["admin"])
        body = deepcopy(old.content)
        body["lead"] += "补充原文的指标口径。"
        version = digests.save_version(db, obj, task, body, member)
        assert auto.digest_scope(db, obj, version)
        digests.audit(
            db,
            member,
            "digest.repair",
            obj.id,
            {
                "version": version.number,
                "previous_version": old.number,
                "task_id": task.id,
                "source_hash": task.source_hash,
                "content_hash": generation.prompt_hash(generation.serialize(body)),
            },
        )
        db.flush()
        assert auto.digest_scope(db, obj, version) == ""
        assert auto.digest_state(db, obj, version)["reason"] == "等待自动检查"
        version.content = dict(body, lead="审计后又修改正文")
        assert auto.digest_scope(db, obj, version)
        version.content = body
        obj.kind = "weekly"
        assert auto.digest_scope(db, obj, version)


def test_retry_failed_digest_review_uses_same_frozen_task_once(published, monkeypatch):
    client, sessions, _, _, _ = published
    issue, cid = ready_digest(published, monkeypatch, kind="weekly")
    route = f"/api/admin/digests/{issue['id']}/review-retry"

    def timeout(*args):
        raise aux.GenerationFailure("timeout", "测试模型超时")

    queued = []
    monkeypatch.setattr("app.model_provider.run_codex", timeout)
    monkeypatch.setattr(aux, "dispatch", lambda task_id: queued.append(task_id))
    aux.run_review.run(cid)
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        assert (check.status, check.attempts, check.error_code) == ("failed", 1, "timeout")
        snapshot = deepcopy(check.source_snapshot)
        contract = (check.prompt, check.model, check.provider, check.reasoning_effort, check.requested_by)
        payload = {"expected_revision": db.get(DigestIssue, issue["id"]).revision}
        check.source_snapshot = dict(snapshot, article={})
        db.commit()
        assert client.post(route, json=payload).status_code == 409
        check.source_snapshot = snapshot
        check.result = {"issues": [{"claim": "保留既有审核意见"}]}
        db.commit()
        assert client.post(route, json=payload).status_code == 409
        check.result = None
        db.commit()
    assert client.post(route, json={"expected_revision": payload["expected_revision"] + 1}).status_code == 409
    sign_in(client, "reader")
    assert client.post(route, json=payload).status_code == 403
    sign_in(client)
    response = client.post(route, json=payload)
    assert response.status_code == 202, response.text
    assert response.json()["id"] == cid and response.json()["status"] == "queued"
    assert client.post(route, json=payload).status_code == 409
    assert queued == [cid]
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        assert check.attempts == 1 and check.source_snapshot == snapshot
        assert (
            check.prompt,
            check.model,
            check.provider,
            check.reasoning_effort,
            check.requested_by,
        ) == contract
        audit = db.scalar(select(AuditEntry).where(AuditEntry.action == "digest.review_retry"))
        assert audit.details == {"version": 1, "review_id": cid, "attempts": 1, "error_code": "timeout"}
        assert auto.publish_digests(db, now()) == []
    aux.run_review.run(cid)
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        assert (check.status, check.attempts, check.error_code) == ("failed", 2, "timeout")
    assert client.post(route, json=payload).status_code == 409
    assert queued == [cid]


def test_weekly_correction_requires_reported_claim_and_new_independent_review(published, monkeypatch):
    client, sessions, _, _, _ = published
    issue, cid = ready_digest(published, monkeypatch, kind="weekly")
    pass_digest(sessions, cid, monkeypatch)
    claim = "结论仅适用于文中工况。"
    changed = "仅在原文给出的测试条件下观察到该结果。"
    route = f"/api/admin/digests/{issue['id']}/review-corrections"
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        source = check.source_snapshot
        ref = source["citations"][0]
        finding = {
            "severity": "warning",
            "section": "insight",
            "claim": claim,
            "explanation": "需要说明样本范围",
            "suggested_change": changed,
            "evidence": [{key: ref[key] for key in ("document_version_id", "block_id", "quote")}],
        }
        check.result = dict(check.result, issues=[finding])
        db.commit()
        obj = db.get(DigestIssue, issue["id"])
        revision = obj.revision
        old_body = deepcopy(digests.latest_version(db, obj).content)
        assert auto.publish_digests(db, now()) == []
    payload = {
        "review_id": cid,
        "expected_revision": revision,
        "corrections": [{"claim": claim, "replacement": changed}],
    }
    assert (
        client.post(
            route, json=dict(payload, corrections=[{"claim": "标题", "replacement": changed}])
        ).status_code
        == 422
    )
    assert client.post(route, json=dict(payload, review_id="0" * 36)).status_code == 409
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        obj.automatic_hold = True
        db.commit()
        assert client.post(route, json=dict(payload, expected_revision=obj.revision)).status_code == 409
        obj.automatic_hold = False
        db.commit()
        payload["expected_revision"] = obj.revision
    sign_in(client, "reader")
    assert client.post(route, json=payload).status_code == 403
    sign_in(client)
    with sessions() as db:
        postgres = db.bind.dialect.name == "postgresql"
    if postgres:
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        start = Barrier(2)

        def submit():
            start.wait(timeout=10)
            return client.post(route, json=payload).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: submit(), range(2)))
        assert sorted(statuses) == [200, 409]
    else:
        response = client.post(route, json=payload)
        assert response.status_code == 200, response.text
    assert client.post(route, json=payload).status_code == 409
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        version = digests.latest_version(db, obj)
        expected = deepcopy(old_body)
        block = expected["themes"][0]["insight"]["blocks"][0]
        block["text"] = block["text"].replace(claim, changed)
        assert version.number == 2 and version.content == expected
        assert obj.status == "draft" and not obj.automatic_hold
        audit = db.scalar(select(AuditEntry).where(AuditEntry.action == "digest.review_correction"))
        assert audit.details["review_id"] == cid
        assert audit.details["previous_content_hash"] == generation.prompt_hash(
            generation.serialize(old_body)
        )
        assert audit.details["content_hash"] == generation.prompt_hash(generation.serialize(expected))
        task = db.get(DigestTask, version.task_id)
        frozen = task.source_snapshot
        task.source_snapshot = {**frozen, "window_start": "changed"}
        assert auto.digest_scope(db, obj, version)
        task.source_snapshot = frozen
        auto.enqueue_digests(db)
        db.commit()
        second = db.scalar(
            select(EditorialReviewTask).where(
                EditorialReviewTask.digest_id == obj.id, EditorialReviewTask.version == 2
            )
        )
        assert second and second.id != cid and second.status == "queued"
        second_id = second.id
        assert auto.publish_digests(db, now()) == []
    pass_digest(sessions, second_id, monkeypatch)
    with sessions() as db:
        assert auto.publish_digests(db, now()) == [issue["id"]]
        db.commit()
        assert auto.publish_digests(db, now()) == []
        audit = db.scalar(select(AuditEntry).where(AuditEntry.action == "digest.publish"))
        assert audit.details["review_mode"] == "automatic" and audit.details["review_task_id"] == second_id


def test_weekly_table_correction_adds_only_matching_frozen_evidence(published, monkeypatch):
    _, sessions, _, _, _ = published
    issue, _ = ready_digest(published, monkeypatch, kind="weekly")
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        version = digests.latest_version(db, obj)
        body = deepcopy(version.content)
        source = deepcopy(db.get(DigestTask, version.task_id).source_snapshot)
    refs = source["articles"][0]["sources"]
    ref = dict(refs[0], id="frozen-extra", block_id="table-3")
    refs.append(ref)
    block = body["themes"][0]["insight"]["blocks"][0]
    block.update(type="table", text="", headers=["实验结论"], rows=[["原值甲和原值乙"]])
    issues = [{"section": "insight", "claim": claim, "evidence": [ref]} for claim in ("原值甲", "原值乙")]
    changes = [
        digests.ReviewCorrection(claim=i["claim"], replacement=i["claim"] + "的实测值") for i in issues
    ]
    result = digests.corrected_weekly_content(body, source, issues, changes)
    edited = result["themes"][0]["insight"]["blocks"][0]
    assert edited["rows"] == [["原值甲的实测值和原值乙的实测值"]]
    assert edited["evidence_ids"] == [*block["evidence_ids"], "frozen-extra"]
    assert result["themes"][0]["reading"] == body["themes"][0]["reading"]
    assert block["rows"] == [["原值甲和原值乙"]]


@pytest.mark.parametrize("kind", ["daily", "weekly"])
def test_digest_generate_check_publish_and_no_duplicate_notification(published, monkeypatch, kind):
    client, sessions, _, aid, _ = published
    warnings = ["结论适用于文中工况，正文已交代适用范围。"]
    issue, cid = ready_digest(published, monkeypatch, kind, generation_warnings=warnings)
    with sessions() as db:
        assert auto.publish_digests(db, now()) == []
    pass_digest(sessions, cid, monkeypatch, generation_warnings=warnings)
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
        "missing_generation_checks",
        "new_generation_warning",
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
        elif case == "missing_generation_checks":
            task.validation = None
        elif case == "new_generation_warning":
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


def test_daily_generation_warning_confirmed_by_independent_review_stays_draft(published, monkeypatch):
    import json

    _, sessions, _, _, _ = published
    warning = "核对概览中的样本范围"
    issue, cid = ready_digest(published, monkeypatch, generation_warnings=[warning])

    def model(binary, directory, *_):
        source = json.loads((directory / "source.json").read_text())
        assert source["generation_warnings"] == [warning]
        result = clean_result(source)
        doc = source["documents"][0]
        ref = source["citations"][0]
        result["issues"] = [
            {
                "severity": "warning",
                "section": "summary",
                "claim": source["article"]["lead"],
                "explanation": "正文概览遗漏关键样本条件",
                "suggested_change": "补充原文中的样本条件",
                "evidence": [
                    {
                        "document_version_id": doc["document_version_id"],
                        "block_id": ref["block_id"],
                        "quote": ref["quote"],
                    }
                ],
            }
        ]
        return result, {}

    monkeypatch.setattr("app.model_provider.run_codex", model)
    aux.run_review.run(cid)
    with sessions() as db:
        assert db.get(EditorialReviewTask, cid).status == "succeeded"
        obj = db.get(DigestIssue, issue["id"])
        assert auto.publish_digests(db, now()) == []
        assert obj.status == "draft"
        assert (
            auto.digest_state(db, obj, digests.latest_version(db, obj))["reason"]
            == "正文概览遗漏关键样本条件"
        )


def test_weekly_new_warning_invalidates_earlier_check(published, monkeypatch):
    _, sessions, _, _, _ = published
    issue, cid = ready_digest(published, monkeypatch, kind="weekly")
    pass_digest(sessions, cid, monkeypatch)
    with sessions() as db:
        task = db.get(DigestTask, issue["task"]["id"])
        task.validation = dict(task.validation, generation_warnings=["周报口径待核对"])
        db.flush()
        assert auto.publish_digests(db, now()) == []
        obj = db.get(DigestIssue, issue["id"])
        assert (
            auto.digest_state(db, obj, digests.latest_version(db, obj))["reason"]
            == "正文或来源已变化，旧检查结果不能放行"
        )


def test_policy_is_admin_only_and_resume_keeps_start(admin):
    client, _, _ = admin
    first = client.put("/api/admin/publication/automatic", json={"enabled": True}).json()
    client.put("/api/admin/publication/automatic", json={"enabled": False})
    second = client.put("/api/admin/publication/automatic", json={"enabled": True}).json()
    assert first["start_at"] == second["start_at"]
    sign_in(client, "reader")
    assert client.put("/api/admin/publication/automatic", json={"enabled": False}).status_code == 403


def test_scheduled_daily_keeps_full_input_without_model_budget_and_advances(published, monkeypatch):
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
        assert len(tasks) == 1 and tasks[0].status == "succeeded"
        assert tasks[0].provider == "local" and tasks[0].usage is None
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


@pytest.mark.parametrize("kind", ["daily", "weekly"])
def test_digest_review_provider_budgets(published, monkeypatch, kind):
    from app.config import settings
    import json

    _, sessions, _, _, _ = published
    _, cid = ready_digest(published, monkeypatch, kind=kind)
    with sessions() as db:
        check = db.get(EditorialReviewTask, cid)
        snapshot = deepcopy(check.source_snapshot)
        snapshot["digest_sources"]["kind"] = kind
        check.source_snapshot = snapshot
        check.provider, check.model, check.reasoning_effort = (
            "deepseek",
            settings.deepseek_model,
            settings.deepseek_reasoning_effort,
        )
        db.commit()

    def model(directory, model, effort, timeout, key, budget, *, full_read_budget=False):
        assert budget == settings.paper_output_tokens
        assert full_read_budget == (kind == "weekly")
        assert model == settings.deepseek_model and effort == settings.deepseek_reasoning_effort
        source = json.loads((directory / "source.json").read_text())
        return clean_result(source), {"input_tokens": 42000}

    monkeypatch.setattr("app.model_provider.run_deepseek", model)
    aux.run_review.run(cid)
    with sessions() as db:
        assert db.get(EditorialReviewTask, cid).status == "succeeded"
