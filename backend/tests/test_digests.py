import json
import sys
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from app import cli, digests as d, digest_worker as dw, worker
from app.config import settings
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestSchedule,
    DigestTask,
    DigestVersion,
)
from conftest import full_content, sign_in


@pytest.fixture
def published(parsed, monkeypatch):
    client, sessions, ids, document, evidence = parsed
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(dw, "dispatch", lambda _: True)
    end = d.latest_cutoff(d.now(), "daily", d.ScheduleConfig())
    content = full_content(evidence["id"])
    content["source_date"] = (end - timedelta(hours=1)).date().isoformat()
    content["insight"]["blocks"][0]["evidence_ids"] = [evidence["id"]]
    a = client.post("/api/admin/articles", json={"event_key": "digest-source", "content": content}).json()
    response = client.post(
        f"/api/admin/articles/{a['id']}/publish",
        json={"expected_revision": a["revision"], "evidence_reviewed": True},
    )
    assert response.status_code == 200
    with sessions() as db:
        article = db.get(Article, a["id"])
        article.first_published_at = end - timedelta(hours=1)
        entry = db.scalar(
            select(AuditEntry).where(AuditEntry.action == "article.publish", AuditEntry.target_id == a["id"])
        )
        entry.created_at = end - timedelta(hours=1)
        db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == a["id"])).created_at = (
            end - timedelta(hours=2)
        )
        db.commit()
    return client, sessions, ids, a["id"], end.date().isoformat()


def create(env, kind="daily", day=None):
    client, _, _, _, default_day = env
    response = client.post("/api/admin/digests", json={"kind": kind, "cutoff_date": day or default_day})
    assert response.status_code == 202, response.text
    return response.json()


def output(source):
    themes = []
    groups = [[a] for a in source["articles"]] if source["kind"] == "daily" else [source["articles"]]
    for group in groups:
        refs = list(dict.fromkeys(e["id"] for a in group for e in a["sources"]))
        section = {
            "lead": "测试解读与判断有明确来源。",
            "blocks": [
                {
                    "type": "paragraph",
                    "text": "测试环境的来源分析，结论仅适用于文中工况。",
                    "evidence_ids": refs,
                }
            ],
        }
        themes.append(
            {
                "title": "监测方法的适用条件",
                "article_ids": [a["id"] for a in group],
                "reading": deepcopy(section),
                "insight": deepcopy(section),
            }
        )
    return {
        "content": {
            "title": "测试期次汇总",
            "lead": "本期依据已审核版本整理。",
            "themes": themes,
            "omitted_articles": [],
        },
        "warnings": [],
    }


def execute(env, issue, monkeypatch, mutation=None):
    _, sessions, _, _, _ = env
    calls = []

    def provider(binary, directory, model, effort, timeout):
        import json

        source = json.loads((directory / "source.json").read_text())
        calls.append((model, effort, source))
        value = output(source)
        if mutation:
            mutation(value)
        return value, {"input_tokens": 100, "output_tokens": 200}

    monkeypatch.setattr(worker, "run_codex", provider)
    dw.generate_digest.run(issue["task"]["id"])
    return calls


def test_only_empty_daily_section_lead_extra_is_ignored():
    raw = output({"kind": "daily", "articles": [{"id": "a", "sources": [{"id": "e"}]}]})
    section = raw["content"]["themes"][0]["reading"]
    section["lead_extra"] = None
    parsed, repaired = dw.parse_output(raw, "daily")
    assert repaired and parsed.content.themes[0].reading.lead == section["lead"]
    assert "lead_extra" in section
    with pytest.raises(ValidationError):
        dw.parse_output(raw, "weekly")
    section["lead_extra"] = "须保留的正文"
    with pytest.raises(ValidationError):
        dw.parse_output(raw, "daily")
    section["lead_extra"] = None
    section["other"] = None
    with pytest.raises(ValidationError):
        dw.parse_output(raw, "daily")


def recover_daily_cli(monkeypatch, sessions, issue_id, owner="admin"):
    monkeypatch.setattr(cli, "SessionLocal", sessions)
    monkeypatch.setattr(sys, "argv", ["app.cli", "recover-daily-output", issue_id, "--owner", owner])
    cli.main()


def test_legacy_daily_cli_recovers_only_matching_saved_output_once(published, monkeypatch, capsys):
    client, sessions, _, _, _ = published
    issue = create(published)
    client.put("/api/admin/digests/schedule", json={"enabled": True, "config": {}}).raise_for_status()
    with sessions() as db:
        task = db.get(DigestTask, issue["task"]["id"])
        task.status, task.error_code, task.automatic, task.attempts = "failed", "generation_error", True, 1
        task.usage = {"input_tokens": 75}
        directory = dw.generation.prepare_run(task)
        raw = output(task.source_snapshot)
        raw["content"]["themes"][0]["reading"]["lead_extra"] = None
        raw["warnings"] = ["仍需核对的限制"]
        (directory / "response.json").write_text(json.dumps(raw))
        local_now = db.get(DigestIssue, issue["id"]).window_end + timedelta(minutes=5)
        db.commit()
    monkeypatch.setattr(dw, "now", lambda: local_now)
    request = json.loads((directory / "request.json").read_text())
    (directory / "request.json").write_text(json.dumps({**request, "source_hash": "wrong"}))
    with pytest.raises(SystemExit):
        recover_daily_cli(monkeypatch, sessions, issue["id"])
    assert "已保存的请求与原任务记录不一致" in capsys.readouterr().err
    with sessions() as db:
        assert db.get(DigestTask, task.id).status == "failed"
    (directory / "request.json").write_text(json.dumps(request))
    source_path = directory / "source.json"
    source = source_path.read_text()
    source_path.write_text("{}")
    with pytest.raises(SystemExit):
        recover_daily_cli(monkeypatch, sessions, issue["id"])
    assert "已保存的来源快照与原任务记录不一致" in capsys.readouterr().err
    source_path.write_text(source)
    dw.digest_tick.run()
    dw.digest_tick.run()
    with sessions() as db:
        assert db.get(DigestTask, task.id).status == "failed"
    with pytest.raises(SystemExit):
        recover_daily_cli(monkeypatch, sessions, issue["id"], owner="reader")
    assert "需要有效管理员账号" in capsys.readouterr().err
    recover_daily_cli(monkeypatch, sessions, issue["id"])
    assert "已恢复草稿" in capsys.readouterr().out
    recover_daily_cli(monkeypatch, sessions, issue["id"])
    assert "本期已有汇总版本" in capsys.readouterr().out
    with sessions() as db:
        recovered = db.get(DigestTask, task.id)
        assert recovered.status == "succeeded" and recovered.attempts == 1
        assert recovered.usage == {"input_tokens": 75} and recovered.error_code is None
        assert recovered.validation["generation_warnings"] == raw["warnings"]
        assert db.scalar(select(func.count()).select_from(DigestVersion)) == 1
        digest = db.get(DigestIssue, issue["id"])
        assert digest.published_version is None and digest.automatic_hold
        assert db.scalar(select(func.count()).where(AuditEntry.action == "digest.output_recovered")) == 1


def test_legacy_daily_cli_recovers_recorded_catchup_without_replacing_evidence(published, monkeypatch, capsys):
    _, sessions, ids, _, _ = published
    issue = create(published)
    with sessions() as db:
        task = db.get(DigestTask, issue["task"]["id"])
        task.status, task.error_code, task.automatic, task.attempts = "failed", "invalid_json", True, 1
        task.provider = "deepseek"
        digest = db.get(DigestIssue, issue["id"])
        digest.window_end += timedelta(minutes=4)
        local_now = digest.window_end + timedelta(minutes=1)
        digest.edition = "interim"
        task.source_snapshot = {**task.source_snapshot, "edition": "interim"}
        task.source_hash = dw.generation.prompt_hash(dw.generation.serialize(task.source_snapshot))
        directory = dw.generation.prepare_run(task)
        call_dir = directory / "article" / "call-1"
        call_dir.mkdir(parents=True)
        (call_dir / "execution.json").write_text(
            json.dumps(
                dict(
                    provider=task.provider,
                    model=task.model,
                    finish_reason="stop",
                    http_status=200,
                    outcome="failed",
                )
            )
        )
        (call_dir / "source.json").write_text(json.dumps(task.source_snapshot))
        raw = output(task.source_snapshot)
        raw["warnings"] = ["仅有示例，未做现场验证"]
        body = json.dumps(raw).replace(']}, "insight":', '], "insight":', 1)
        with pytest.raises(json.JSONDecodeError):
            json.loads(body)
        path = call_dir / "provider-content.txt"
        path.write_text(body)
        db.commit()
    with pytest.raises(SystemExit):
        recover_daily_cli(monkeypatch, sessions, issue["id"])
    assert "阶段摘要缺少自动创建记录" in capsys.readouterr().err
    with sessions() as db:
        assert db.get(DigestTask, task.id).status == "failed"
        db.add(
            AuditEntry(
                action="digest.catchup_created",
                target_id="daily-catchup-" + str(local_now.astimezone(d.TZ).date()),
                details={"issue_id": issue["id"]},
                member_id=ids["admin"],
            )
        )
        db.commit()
    path.write_text(
        body.replace(
            raw["content"]["themes"][0]["reading"]["blocks"][0]["evidence_ids"][0], "invalid-evidence"
        )
    )
    with pytest.raises(SystemExit):
        recover_daily_cli(monkeypatch, sessions, issue["id"])
    assert "正文为空或证据不属于主题关联文章" in capsys.readouterr().err
    with sessions() as db:
        assert not d.latest_version(db, db.get(DigestIssue, issue["id"]))
    path.write_text(body)
    recover_daily_cli(monkeypatch, sessions, issue["id"])
    recover_daily_cli(monkeypatch, sessions, issue["id"])
    with sessions() as db:
        recovered = db.get(DigestTask, task.id)
        assert recovered.status == "succeeded" and recovered.attempts == 1
        assert recovered.validation["generation_warnings"] == raw["warnings"]
        assert db.get(DigestIssue, issue["id"]).published_version is None
        saved = db.scalar(select(DigestVersion)).content
        assert saved == {
            **d.DigestContent.model_validate(raw["content"]).model_dump(mode="json"),
            "title": f"{local_now.astimezone(d.TZ):%Y-%m-%d} 测试期次汇总",
        }
        assert db.scalar(select(func.count()).where(AuditEntry.action == "digest.output_recovered")) == 1


def test_calendar_workdays_weekly_and_half_open(monkeypatch):
    monkeypatch.setattr(d, "now", lambda: datetime(2026, 11, 9, 12, tzinfo=timezone.utc))
    cfg = d.ScheduleConfig()
    start, end = d.period("daily", datetime(2026, 11, 9).date(), cfg)
    assert start.astimezone(d.TZ).isoformat() == "2026-11-06T08:30:00+08:00"
    assert end.astimezone(d.TZ).isoformat() == "2026-11-09T08:30:00+08:00"
    start, end = d.period("weekly", datetime(2026, 11, 6).date(), cfg)
    assert start.astimezone(d.TZ).isoformat() == "2026-10-30T17:00:00+08:00"
    assert d.next_cutoff(end, "weekly", cfg).astimezone(d.TZ).date().isoformat() == "2026-11-13"
    with pytest.raises(Exception):
        d.period("daily", datetime(2026, 11, 8).date(), cfg)


def test_selection_uses_audited_version_and_boundaries(published):
    client, sessions, _, aid, day = published
    base = client.get("/api/admin/digests/selection", params={"kind": "daily", "cutoff_date": day}).json()
    assert len(base["articles"]) == 1 and base["articles"][0]["version"] == 1
    current = client.get("/api/admin/articles/" + aid).json()
    new = deepcopy(current["content"])
    new["title"] = "尚未发布的修改"
    assert (
        client.put(
            "/api/admin/articles/" + aid, json={"expected_revision": current["revision"], "content": new}
        ).status_code
        == 200
    )
    snap = client.get("/api/admin/digests/selection", params={"kind": "daily", "cutoff_date": day}).json()
    assert snap["articles"][0]["content"]["title"] != "尚未发布的修改"
    for point, count in [(base["window_start"], 1), (base["window_end"], 0)]:
        with sessions() as db:
            a = db.get(Article, aid)
            a.first_published_at = datetime.fromisoformat(point)
            entry = db.scalar(
                select(AuditEntry).where(AuditEntry.action == "article.publish", AuditEntry.target_id == aid)
            )
            entry.created_at = a.first_published_at
            # Keep the source recent even at a Monday window's Friday boundary.
            v = db.scalar(
                select(ArticleVersion).where(ArticleVersion.article_id == aid, ArticleVersion.number == 1)
            )
            v.content = dict(v.content, source_date=a.first_published_at.astimezone(d.TZ).date().isoformat())
            db.commit()
        snap = client.get("/api/admin/digests/selection", params={"kind": "daily", "cutoff_date": day}).json()
        assert len(snap["articles"]) == count


@pytest.mark.parametrize("case", ["unknown", "old", "future", "unreviewed"])
def test_background_and_missing_approval_excluded(published, case):
    client, sessions, _, aid, day = published
    with sessions() as db:
        a = db.get(Article, aid)
        v = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == aid))
        if case == "unreviewed":
            entry = db.scalar(
                select(AuditEntry).where(AuditEntry.action == "article.publish", AuditEntry.target_id == aid)
            )
            entry.details = {"version": 1, "evidence_reviewed": False}
        else:
            value = (
                None
                if case == "unknown"
                else (
                    a.first_published_at.astimezone(d.TZ).date() + timedelta(days=-31 if case == "old" else 1)
                ).isoformat()
            )
            v.content = dict(v.content, source_date=value)
        db.commit()
    issue = create(published)
    assert issue["task"]["status"] == "empty" and not issue["content"]
    assert len(issue["excluded"]) == 1


def test_draft_generation_repeat_and_publish_version_isolation(published, monkeypatch):
    client, sessions, _, aid, _ = published
    issue = create(published)
    assert create(published)["id"] == issue["id"]
    calls = execute(published, issue, monkeypatch)
    dw.generate_digest.run(issue["task"]["id"])
    assert len(calls) == 1 and calls[0][:2] == ("gpt-6.1-sol", "medium")
    issue = client.get("/api/admin/digests/" + issue["id"]).json()
    assert issue["status"] == "draft" and issue["version"] == 1
    assert client.get("/api/digests/" + issue["id"]).status_code == 404
    route = "/api/admin/digests/" + issue["id"]
    assert (
        client.post(
            route + "/publish", json={"expected_revision": issue["revision"], "evidence_reviewed": False}
        ).status_code
        == 422
    )
    issue = client.post(
        route + "/publish", json={"expected_revision": issue["revision"], "evidence_reviewed": True}
    ).json()
    published_content = client.get("/api/digests/" + issue["id"]).json()["content"]
    changed = deepcopy(issue["content"])
    changed["title"] = "修订草稿"
    edited = client.put(route, json={"expected_revision": issue["revision"], "content": changed}).json()
    assert edited["version"] == 2 and edited["published_version"] == 1
    assert client.get("/api/digests/" + issue["id"]).json()["content"] == published_content
    assert (
        client.put(route, json={"expected_revision": issue["revision"], "content": changed}).status_code
        == 409
    )
    with sessions() as db:
        task = db.scalar(select(DigestTask))
        assert task.usage["input_tokens"] == 100
        assert db.scalar(select(func.count()).select_from(DigestTask)) == 1


def test_withdrawn_source_blocks_generation_and_member_digest(published, monkeypatch):
    client, sessions, _, aid, _ = published
    issue = create(published)
    execute(published, issue, monkeypatch)
    route = "/api/admin/digests/" + issue["id"]
    issue = client.get(route).json()
    issue = client.post(
        route + "/publish", json={"expected_revision": issue["revision"], "evidence_reviewed": True}
    ).json()
    a = client.get("/api/admin/articles/" + aid).json()
    assert (
        client.post(
            "/api/admin/articles/" + aid + "/withdraw", json={"expected_revision": a["revision"]}
        ).status_code
        == 200
    )
    assert client.get("/api/digests/" + issue["id"]).status_code == 404
    assert client.get("/api/digests").json()["total"] == 0
    assert client.get(route).json()["checks"]["errors"]
    r = client.post(route + "/regenerate", json={"expected_revision": issue["revision"]}).json()
    assert r["task"]["status"] == "empty"


def test_article_republication_warns_without_changing_digest(published, monkeypatch):
    client, _, _, aid, _ = published
    issue = create(published)
    execute(published, issue, monkeypatch)
    before = client.get("/api/admin/digests/" + issue["id"]).json()
    a = client.get("/api/admin/articles/" + aid).json()
    content = deepcopy(a["content"])
    content["title"] = "文章已审核更正"
    edited = client.put(
        "/api/admin/articles/" + aid, json={"expected_revision": a["revision"], "content": content}
    ).json()
    client.post(
        "/api/admin/articles/" + aid + "/publish",
        json={"expected_revision": edited["revision"], "evidence_reviewed": True},
    )
    after = client.get("/api/admin/digests/" + issue["id"]).json()
    assert after["content"] == before["content"] and after["sources"][0]["version"] == 1
    assert after["checks"]["warnings"]


@pytest.mark.parametrize("case", ["foreign_article", "foreign_evidence", "missing_article", "empty_block"])
def test_invalid_generation_rolls_back(published, monkeypatch, case):
    def mutate(result):
        content = result["content"]
        theme = content["themes"][0]
        if case == "foreign_article":
            theme["article_ids"] = ["unknown"]
        if case == "foreign_evidence":
            theme["reading"]["blocks"][0]["evidence_ids"] = ["unknown"]
        if case == "missing_article":
            content["themes"] = []
        if case == "empty_block":
            theme["insight"]["blocks"][0]["text"] = " "

    client, sessions, _, _, _ = published
    issue = create(published)
    execute(published, issue, monkeypatch, mutate)
    result = client.get("/api/admin/digests/" + issue["id"]).json()
    assert result["task"]["status"] == "failed" and result["content"] is None
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(DigestVersion)) == 0


def test_weekly_independent_of_daily_and_retry_frozen_input(published, monkeypatch):
    client, sessions, _, _, day = published
    # Mark daily's material as editorially omitted. Weekly must still read the published article itself.
    daily = create(published)
    execute(
        published,
        daily,
        monkeypatch,
        lambda result: result["content"].update(
            themes=[], omitted_articles=[{"article_id": published[3], "reason": "日报未选，本周仍可讨论"}]
        ),
    )
    at = datetime.fromisoformat(day).replace(tzinfo=d.TZ) + timedelta(days=7)
    monkeypatch.setattr(d, "now", lambda: at)
    cutoff = d.latest_cutoff(at, "weekly", d.ScheduleConfig()).date().isoformat()
    weekly = create(published, "weekly", cutoff)
    assert len(weekly["sources"]) == 1
    execute(
        published,
        weekly,
        monkeypatch,
        lambda result: result["content"]["themes"][0].update(article_ids=["bad"]),
    )
    before = client.get("/api/admin/digests/" + weekly["id"]).json()
    hash_before = before["task"]["source_hash"]
    retried = client.post(
        "/api/admin/digests/" + weekly["id"] + "/retry", json={"expected_revision": before["revision"]}
    ).json()
    execute(published, retried, monkeypatch)
    after = client.get("/api/admin/digests/" + weekly["id"]).json()
    assert after["task"]["status"] == "succeeded" and after["task"]["attempts"] == 2
    assert after["task"]["source_hash"] == hash_before


def test_empty_permissions_schedule_and_recovery(admin, monkeypatch):
    client, sessions, ids = admin
    monkeypatch.setattr(dw, "dispatch", lambda _: True)
    cfg = d.ScheduleConfig()
    date = d.latest_cutoff(d.now(), "daily", cfg).date().isoformat()
    response = client.post("/api/admin/digests", json={"kind": "daily", "cutoff_date": date}).json()
    assert response["task"]["status"] == "empty"
    assert (
        client.post("/api/admin/digests", json={"kind": "daily", "cutoff_date": date}).json()["id"]
        == response["id"]
    )
    schedule = client.put(
        "/api/admin/digests/schedule", json={"enabled": True, "config": cfg.model_dump()}
    ).json()
    assert schedule["config"]["daily_weekends"] is False
    with sessions() as db:
        s = db.get(DigestSchedule, "team")
        s.next_daily = d.latest_cutoff(d.now(), "daily", cfg)
        db.commit()
    dw.digest_tick.run()
    dw.digest_tick.run()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(DigestIssue)) == 1
        assert db.scalar(select(func.count()).select_from(DigestTask)) == 1
    sign_in(client, "reader")
    assert client.get("/api/admin/digests").status_code == 403
    assert client.post("/api/admin/digests", json={"kind": "daily", "cutoff_date": date}).status_code == 403
    assert client.get("/api/digests/" + response["id"]).status_code == 404


def test_input_size_and_interruption(published, monkeypatch):
    client, sessions, _, _, _ = published
    monkeypatch.setattr(settings, "digest_max_source_chars", 10)
    assert (
        client.post("/api/admin/digests", json={"kind": "daily", "cutoff_date": published[4]}).status_code
        == 422
    )
    monkeypatch.setattr(settings, "digest_max_source_chars", 240000)
    issue = create(published)
    with sessions() as db:
        task = db.get(DigestTask, issue["task"]["id"])
        task.status = "processing"
        task.started_at = d.now() - timedelta(hours=1)
        db.commit()
    dw.digest_tick.run()
    with sessions() as db:
        assert db.get(DigestTask, issue["task"]["id"]).status == "failed"


def test_automatic_limit_and_source_withdrawal_before_model(published, monkeypatch):
    client, sessions, ids, aid, day = published
    issue = create(published)
    with sessions() as db:
        task = db.get(DigestTask, issue["task"]["id"])
        task.automatic = True
        db.add(
            DigestSchedule(
                id="team",
                enabled=True,
                config=d.ScheduleConfig().model_dump(),
                requested_by=ids["admin"],
                next_daily=d.latest_cutoff(d.now(), "daily", d.ScheduleConfig()),
                next_weekly=d.next_cutoff(d.now(), "weekly", d.ScheduleConfig()),
            )
        )
        db.commit()
    monkeypatch.setattr(settings, "digest_daily_automatic_limit", 1)
    dw.digest_tick.run()
    with sessions() as db:
        assert "上限" in db.get(DigestSchedule, "team").last_error
        assert db.scalar(select(func.count()).select_from(DigestTask)) == 1
        db.get(Article, aid).status = "withdrawn"
        db.commit()
    monkeypatch.setattr(worker, "run_codex", lambda *a: pytest.fail("撤回来源不得调用模型"))
    dw.generate_digest.run(issue["task"]["id"])
    with sessions() as db:
        assert db.get(DigestTask, issue["task"]["id"]).error_code == "source_unavailable"
        assert db.scalar(select(func.count()).select_from(DigestVersion)) == 0


@pytest.mark.parametrize("kind", ["daily", "weekly"])
def test_current_period_real_dates_idempotence_and_schedule(published, monkeypatch, kind):
    from app import digest_api

    client, sessions, _, article_id, _ = published
    current = datetime(2026, 11, 3, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(d, "now", lambda: current)
    monkeypatch.setattr(digest_api, "now", lambda: current)
    with sessions() as db:
        article = db.get(Article, article_id)
        article.first_published_at = current - timedelta(minutes=5)
        entry = db.scalar(
            select(AuditEntry).where(
                AuditEntry.action == "article.publish", AuditEntry.target_id == article_id
            )
        )
        entry.created_at = article.first_published_at
        version = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article_id))
        version.content = {**version.content, "source_date": "2026-10-23"}
        db.commit()
    payload = {"kind": kind, "cutoff_at": current.isoformat()}
    result = client.post("/api/admin/digests/current", json=payload)
    assert result.status_code == 202, result.text
    issue = result.json()
    assert issue["edition"] == "interim"
    assert len(issue["sources"]) == 1
    assert issue["sources"][0]["first_published_at"] == (current - timedelta(minutes=5)).isoformat()
    assert client.post("/api/admin/digests/current", json=payload).json()["id"] == issue["id"]
    assert (
        client.post(
            "/api/admin/digests/current",
            json={"kind": kind, "cutoff_at": (current + timedelta(seconds=1)).isoformat()},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/admin/digests/current", json={"kind": kind, "cutoff_at": "2026-11-03T16:00:00"}
        ).status_code
        == 422
    )
    with sessions() as db:
        task = db.get(DigestTask, issue["task"]["id"])
        assert task.source_snapshot["edition"] == "interim"
        assert not task.automatic
        assert db.get(DigestSchedule, "team") is None


def test_published_digest_enqueues_once_and_preserves_report_link(published, monkeypatch):
    from app.models import ReaderPreferences, Notification

    client, sessions, ids, aid, day = published
    with sessions() as db:
        db.add(ReaderPreferences(member_id=ids["reader"], daily=True, weekly=True, major=False))
        db.commit()
    issue = create(published)
    execute(published, issue, monkeypatch)
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Notification)) == 0
    current = client.get("/api/admin/digests/" + issue["id"]).json()
    response = client.post(
        "/api/admin/digests/" + issue["id"] + "/publish",
        json={"expected_revision": current["revision"], "evidence_reviewed": True},
    )
    assert response.status_code == 200, response.text
    current = response.json()
    assert (
        client.post(
            "/api/admin/digests/" + issue["id"] + "/publish",
            json={"expected_revision": current["revision"], "evidence_reviewed": True},
        ).status_code
        == 200
    )
    with sessions() as db:
        items = list(db.scalars(select(Notification)))
        assert len(items) == 1 and items[0].kind == "daily"
        assert items[0].page == "pages/report/index?id=" + issue["id"]


def test_guest_digest_visibility_matches_published_version(published, monkeypatch):
    from test_diagrams import graph

    client, sessions, _, article_id, _ = published
    with sessions() as db:
        version = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article_id))
        body = deepcopy(version.content)
        body["reading"]["diagram"] = graph(body["reading"]["blocks"][0]["evidence_ids"][0])
        version.content = body
        db.commit()
    issue = create(published)
    execute(published, issue, monkeypatch)
    route = "/api/admin/digests/" + issue["id"]
    issue = client.get(route).json()
    client.post("/api/auth/logout")
    assert client.get("/api/digests/" + issue["id"]).status_code == 404
    assert client.get("/api/digests").json()["total"] == 0
    sign_in(client)
    response = client.post(
        route + "/publish", json={"expected_revision": issue["revision"], "evidence_reviewed": True}
    )
    assert response.status_code == 200
    client.post("/api/auth/logout")
    assert client.get("/api/digests?compact=true").json()["items"][0]["id"] == issue["id"]
    source = client.get("/api/digests/" + issue["id"]).json()["sources"][0]
    assert source["diagram_preview"] == {"from": "数据", "to": "计算", "label": "传入"}
    assert (
        client.post(route + "/withdraw", json={"expected_revision": response.json()["revision"]}).status_code
        == 401
    )


def test_public_automatic_daily_title_uses_cutoff_and_keeps_manual_titles(published, monkeypatch):
    client, sessions, _, _, _ = published
    issue = create(published)
    route = "/api/admin/digests/" + issue["id"]
    reader = "/api/digests/" + issue["id"]
    raw_title = "2026-11-23 工业情报每日摘要（北京时间）：上周统计"
    theme_title = "截至 2026-11-23 的统计"
    canonical = "2026-11-24 工业情报每日摘要（北京时间）：上周统计"
    with sessions() as db:
        digest = db.get(DigestIssue, issue["id"])
        digest.window_end = datetime(2026, 11, 23, 23, 30, tzinfo=timezone.utc)
        db.get(DigestTask, issue["task"]["id"]).automatic = True
        db.commit()

    def model_title(raw):
        raw["content"]["title"] = raw_title
        raw["content"]["themes"][0]["title"] = theme_title

    execute(published, issue, monkeypatch, model_title)
    details = client.get(route).json()
    assert details["content"]["title"] == canonical
    with sessions() as db:
        version = db.scalar(select(DigestVersion))
        assert version.content["title"] == canonical
        version.content = {**version.content, "title": raw_title}
        db.commit()

    def publish(revision):
        response = client.post(
            route + "/publish", json={"expected_revision": revision, "evidence_reviewed": True}
        )
        response.raise_for_status()
        return response.json()

    published_details = publish(details["revision"])
    client.post("/api/auth/logout")
    assert client.get("/api/digests?compact=true").json()["items"][0]["title"] == canonical
    assert client.get("/api/digests").json()["items"][0]["content"]["title"] == canonical
    public_content = client.get(reader).json()["content"]
    assert public_content["title"] == canonical and public_content["themes"][0]["title"] == theme_title
    with sessions() as db:
        assert db.scalar(select(DigestVersion)).content["title"] == raw_title
    sign_in(client)
    edited_title = "11月下旬专题：截至 11月23日 的统计"
    edit = client.put(
        route,
        json={
            "expected_revision": published_details["revision"],
            "content": {**public_content, "title": edited_title},
        },
    ).json()
    publish(edit["revision"])
    assert client.get(reader).json()["content"]["title"] == edited_title
    with sessions() as db:
        obj = db.get(DigestIssue, issue["id"])
        version = d.latest_version(db, obj)
        repair_body = {**version.content, "title": "2026年11月23日每日摘要：修订专题"}
        version.content = repair_body
        db.add(
            AuditEntry(
                member_id=version.author_id,
                action="digest.repair",
                target_id=obj.id,
                details={
                    "version": version.number,
                    "task_id": version.task_id,
                    "content_hash": d.generation.prompt_hash(d.generation.serialize(repair_body)),
                },
            )
        )
        db.commit()
    assert client.get(reader).json()["content"]["title"] == "2026年11月24日每日摘要：修订专题"
