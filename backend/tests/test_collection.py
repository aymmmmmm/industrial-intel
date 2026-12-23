import json
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from app import collection as c, collection_worker as cw, generation, worker
from app.config import settings
from app.extraction import ImportFailure, parse_document
from app.models import (
    Article,
    CollectionBudget,
    CollectionItem,
    CollectionPlan,
    CollectionRun,
    DocumentVersion,
    GenerationTask,
    ImportTask,
    Member,
    now,
)
from conftest import HTML, full_content, sign_in


def config(**kw):
    return c.PlanConfig(
        url="https://source.example/news",
        adapter="html",
        link_selector="article a",
        allowed_path="/posts/",
        category="phm",
        publisher="测试期刊",
        nature="paper",
        **kw,
    ).model_dump()


def listing(*slugs):
    today = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
    return (
        "<article>"
        + "".join(f'<a href="/posts/{s}"><h2>轴承 {s}</h2>{today}</a>' for s in slugs)
        + "</article>"
    ).encode()


@pytest.fixture
def pipeline(admin, monkeypatch):
    client, sessions, ids = admin
    monkeypatch.setattr(settings, "collection_enabled", True)
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 6)
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: True)
    monkeypatch.setattr(cw, "dispatch_run", lambda _: True)
    response = client.post(
        "/api/admin/collection/plans", json={"name": "测试栏目", "config": config(), "enabled": True}
    )
    assert response.status_code == 201
    return client, sessions, ids, response.json()["id"]


def discover(pipeline, monkeypatch, slugs=("a",)):
    client, sessions, ids, plan_id = pipeline
    monkeypatch.setattr(
        cw, "download", lambda *a, **k: (listing(*slugs), "text/html", "https://source.example/news")
    )
    run = client.post(f"/api/admin/collection/plans/{plan_id}/check").json()
    cw.collect_source.run(run["id"])
    cw.reconcile()
    with sessions() as db:
        return [i.id for i in db.scalars(select(CollectionItem).order_by(CollectionItem.title))]


def import_items(pipeline, monkeypatch, unique=False):
    _, sessions, _, _ = pipeline
    today = now().astimezone(ZoneInfo("Asia/Shanghai")).date()

    def download(url):
        html = HTML.replace(
            b"<head>", f'<head><meta property="article:published_time" content="{today}">'.encode()
        )
        if unique:
            html = html.replace(b"400 Hz", ("400 Hz " + url).encode())
        return html, "text/html", url

    monkeypatch.setattr(worker, "download", download)
    with sessions() as db:
        tasks = db.scalars(select(ImportTask.id)).all()
    for tid in tasks:
        worker.import_document.run(tid)


def test_feed_and_html_discovery():
    raw = b"""<rss><channel><item><title>Vibration</title><link>https://source.example/posts/1?utm_source=a</link><pubDate>Tue, 03 Nov 2026 08:00:00 GMT</pubDate></item><item><title>Duplicate</title><link>https://source.example/posts/1</link></item><item><title>External</title><link>http://127.0.0.1/posts/a</link></item></channel></rss>"""
    cfg = config()
    cfg["adapter"] = "feed"
    rows = c.extract_entries(raw, cfg, "https://source.example/feed")
    assert len(rows) == 1 and rows[0]["listed_date"].isoformat() == "2026-11-03"
    assert c.identity("https://arxiv.org/abs/2611.12345v2") == c.identity(
        "http://export.arxiv.org/pdf/2611.12345v2.pdf"
    )
    assert c.identity("https://arxiv.org/abs/2611.12345v1") != c.identity(
        "https://arxiv.org/abs/2611.12345v2"
    )
    with pytest.raises(ImportFailure):
        c.extract_entries(b"<html>blocked</html>", cfg, "https://source.example/feed")
    with pytest.raises(ImportFailure):
        c.extract_entries(b"<!DOCTYPE rss><rss/>", cfg, "https://source.example/feed")
    with pytest.raises(ImportFailure):
        c.extract_entries(b"<html>changed</html>", config(), "https://source.example/news")


def test_feed_collector_ignores_bad_links_without_losing_valid_articles(pipeline, monkeypatch):
    client, sessions, _, _ = pipeline
    feed_url = "https://source.example/feed"
    cfg = {**config(), "url": feed_url, "adapter": "feed"}
    plan_id = client.post(
        "/api/admin/collection/plans", json={"name": "RSS test", "config": cfg, "enabled": True}
    ).json()["id"]
    raw = b"""<rss><channel>
        <item><title>Valid article</title><link>https://source.example/posts/1</link></item>
        <item><title>Contact</title><link>mailto:contact@source.example</link></item>
        <item><title>Broken URL</title><link>https://[</link></item>
        <item><title>Second article</title><link>/posts/2</link></item>
    </channel></rss>"""
    monkeypatch.setattr(cw, "download", lambda *a, **kw: (raw, "application/rss+xml", feed_url))
    run = client.post(f"/api/admin/collection/plans/{plan_id}/check").json()
    cw.collect_source.run(run["id"])
    cw.reconcile()
    with sessions() as db:
        assert db.get(CollectionRun, run["id"]).status == "succeeded"
        assert set(db.scalars(select(CollectionItem.url))) == {
            "https://source.example/posts/1",
            "https://source.example/posts/2",
        }
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 2


def test_json_ld_date_is_publication_only():
    raw = b'<html><head><script type="application/ld+json">{"@graph":[{"@type":"WebSite","datePublished":"2000-01-01"},{"@type":"BlogPosting","datePublished":"2026-11-03","dateModified":"2026-11-04"}]}</script></head><body><article><p>A real industrial article with sufficient visible content for extraction.</p></article></body></html>'
    assert parse_document(raw, "text/html")["published_date"].isoformat() == "2026-11-03"
    raw = raw.replace(b'"datePublished":"2026-11-03",', b"")
    assert parse_document(raw, "text/html")["published_date"] is None


def test_pipeline_real_state_transitions_and_idempotency(pipeline, monkeypatch):
    client, sessions, ids, plan_id = pipeline
    discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    cw.reconcile()
    cw.reconcile()
    calls = []

    def provider(binary, run_dir, model, effort, timeout):
        import json

        src = json.loads((run_dir / "source.json").read_text())
        content = full_content("e1")
        content["source_date"] = src["published_date"]
        content["publisher"] = src["publisher"]
        evidence = [
            {"key": f"e{i}", "block_id": b["id"], "quote": b["text"], "claim": "原文事实", "conditions": ""}
            for i, b in enumerate(src["blocks"][:3], 1)
        ]
        content["reading"]["blocks"][0]["evidence_ids"] = [e["key"] for e in evidence]
        content["insight"]["blocks"][0]["evidence_ids"] = ["e1"]
        calls.append((model, effort))
        return {"content": content, "evidence": evidence, "warnings": []}, {
            "input_tokens": 10,
            "output_tokens": 20,
        }

    monkeypatch.setattr("app.model_provider.run_codex", provider)
    with sessions() as db:
        task = db.scalar(select(GenerationTask))
        tid = task.id
    worker.generate_article.run(tid)
    worker.generate_article.run(tid)
    cw.reconcile()
    discover(pipeline, monkeypatch)
    with sessions() as db:
        item = db.scalar(select(CollectionItem))
        article = db.scalar(select(Article))
        assert item.status == "draft" and article.status == "draft" and article.published_version is None
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 1
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 1
        assert db.scalar(select(CollectionBudget)).reserved == 1
        assert calls == [("gpt-6.1-sol", "medium")]
        assert client.get("/api/articles/" + article.id).status_code == 404


@pytest.mark.parametrize(
    ("original_host", "age_days", "expected_state"),
    [
        ("source.example", 1, "generating"),
        ("other.example", 1, "needs_review"),
        ("source.example", 8, "skipped"),
    ],
)
def test_morning_fallback_checks_original_and_labels_draft(
    pipeline, monkeypatch, original_host, age_days, expected_state
):
    client, sessions, _, _ = pipeline
    monkeypatch.setattr(settings, "morning_supply_enabled", True)
    today = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
    [item_id] = discover(pipeline, monkeypatch)
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        item.config = {
            **item.config,
            "morning_fallback": "补充设备状态监测案例",
            "morning_fallback_day": today.isoformat(),
        }
        import_id = item.import_id
        db.commit()

    date = today - timedelta(days=age_days)
    raw = HTML.replace(
        b"<head>", f'<head><meta property="article:published_time" content="{date}">'.encode()
    )

    def download(url, *, origin):
        assert origin == "source.example"
        return raw, "text/html", url.replace("source.example", original_host)

    monkeypatch.setattr(worker, "download", download)
    worker.import_document.run(import_id)
    with sessions() as db:
        # This source's listing may omit the date. The importer supplies the authoritative date.
        item = db.get(CollectionItem, item_id)
        item.listed_date = None
        db.commit()
    cw.reconcile()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        assert item.status == expected_state
        if expected_state != "generating":
            assert item.generation_id is None
            assert db.scalar(select(func.count()).select_from(CollectionBudget)) == 0
            return
        task = db.get(GenerationTask, item.generation_id)
        assert task.source_snapshot["morning_fallback"] == "补充设备状态监测案例"
        assert task.source_snapshot["morning_fallback_automatic"] is True
        assert task.source_snapshot["published_date"] == str(date)
        assert db.scalar(select(CollectionBudget)).reserved == 1

    def provider(_binary, run_dir, _model, _effort, _timeout):
        source = json.loads((run_dir / "source.json").read_text())
        body = full_content("e1")
        body.update(category=source["category"], publisher=source["publisher"], source_date=str(date))
        evidence = [
            {"key": f"e{i}", "block_id": block["id"], "quote": block["text"], "claim": "原文事实", "conditions": ""}
            for i, block in enumerate(source["blocks"][:3], 1)
        ]
        body["reading"]["blocks"][0]["evidence_ids"] = [e["key"] for e in evidence]
        body["insight"]["blocks"][0]["evidence_ids"] = ["e1"]
        return {"content": body, "evidence": evidence, "warnings": []}, None

    monkeypatch.setattr("app.model_provider.run_codex", provider)
    worker.generate_article.run(task.id)
    with sessions() as db:
        article_id = db.get(GenerationTask, task.id).article_id
        assert generation.is_morning_fallback(db, article_id, {"basis": "现在调整了证据说明"})
    url = f"/api/admin/articles/{article_id}"
    content = client.get(url).json()["content"]
    assert content["category"] == "application"
    assert content["basis"] == generation.MORNING_FALLBACK_LABEL + "依据论文全文"
    assert content["source_date"] == str(date)

    regenerated = client.post(
        url + "/candidates",
        json={
            "expected_revision": 1,
            "request_key": "fallback-regeneration",
            "document_version_id": task.document_version_id,
            "category": content["category"],
            "publisher": content["publisher"],
            "nature": task.source_snapshot["nature"],
        },
    )
    assert regenerated.status_code == 202
    worker.generate_article.run(regenerated.json()["id"])
    revised = client.get(url + "/candidates").json()["items"][0]["content"]
    assert revised["basis"] == content["basis"]


def test_queued_morning_import_stops_after_switch_off_and_allows_explicit_retry(pipeline, monkeypatch):
    client, sessions, _, _ = pipeline
    [item_id] = discover(pipeline, monkeypatch)
    today = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        item.config = {**item.config, "morning_fallback": "设备诊断案例", "morning_fallback_day": str(today)}
        task = db.get(ImportTask, item.import_id)
        task.request_key = c.MORNING_IMPORT_PREFIX + item.id
        import_id = task.id
        db.commit()
    calls = []

    def download(url, *, origin):
        calls.append(origin)
        return HTML, "text/html", url

    monkeypatch.setattr(settings, "morning_supply_enabled", False)
    monkeypatch.setattr(worker, "download", download)
    worker.import_document.run(import_id)
    cw.reconcile()
    with sessions() as db:
        task = db.get(ImportTask, import_id)
        assert task.status == "failed" and task.attempts == 0
    assert not calls
    retry = client.post(f"/api/admin/collection/items/{item_id}/retry")
    assert retry.status_code == 200
    worker.import_document.run(import_id)
    assert calls == ["source.example"]
    with sessions() as db:
        assert db.get(ImportTask, import_id).status == "succeeded"


def test_queued_morning_generation_expires_without_a_model_call(pipeline, monkeypatch):
    client, sessions, _, _ = pipeline
    [item_id] = discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    at = now()
    today = at.astimezone(ZoneInfo("Asia/Shanghai")).date()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        item.config = {**item.config, "morning_fallback": "设备诊断案例", "morning_fallback_day": str(today)}
        db.commit()
    monkeypatch.setattr(settings, "morning_supply_enabled", True)
    cw.reconcile()
    with sessions() as db:
        task_id = db.get(CollectionItem, item_id).generation_id
        assert db.get(GenerationTask, task_id).status == "queued"
    monkeypatch.setattr(worker, "now", lambda: at + timedelta(days=1))
    calls = []

    def provider(task, directory):
        calls.append(task.id)
        raise generation.GenerationFailure("simulated", "验证人工重试")

    monkeypatch.setattr(worker, "run_generation", provider)
    worker.generate_article.run(task_id)
    with sessions() as db:
        task = db.get(GenerationTask, task_id)
        assert (task.status, task.error_code, task.attempts) == ("failed", "morning_fallback_hold", 0)
    assert not calls
    response = client.post("/api/admin/collection/batch", json={"request_key": "checked-retry", "item_ids": [item_id]})
    assert response.status_code == 202
    worker.generate_article.run(task_id)
    assert calls == [task_id]
    with sessions() as db:
        assert db.get(GenerationTask, task_id).error_code == "simulated"


def test_daily_budget_covers_publishers_and_prefers_newer_originals(pipeline, monkeypatch):
    _, sessions, _, _ = pipeline
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 2)
    discover(pipeline, monkeypatch, ("a", "b", "c", "d"))
    cw.reconcile()
    import_items(pipeline, monkeypatch, unique=True)
    today = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
    with sessions() as db:
        items = db.scalars(select(CollectionItem).order_by(CollectionItem.title)).all()
        for index, (item, publisher, age) in enumerate(
            zip(items, ["arXiv", "arXiv", "arXiv", "PHM"], [9, 2, 1, 3], strict=True)
        ):
            item.config = {**item.config, "publisher": publisher}
            item.created_at = now() - timedelta(days=10 - index)
            item.listed_date = None
            task = db.get(ImportTask, item.import_id)
            db.get(DocumentVersion, task.version_id).published_date = today - timedelta(days=age)
        db.commit()
    cw.reconcile()
    with sessions() as db:
        assert [
            item.status for item in db.scalars(select(CollectionItem).order_by(CollectionItem.title))
        ] == ["ready", "budget_wait", "generating", "generating"]
        assert db.get(CollectionBudget, today).reserved == 2


def test_identical_body_and_budget_limit(pipeline, monkeypatch):
    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch, ("a", "b"))
    import_items(pipeline, monkeypatch)
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 1
        assert db.scalar(select(CollectionBudget)).reserved == 1
    # Both candidates reuse one queued task even if the URL differs.
    with sessions() as db:
        assert len({i.generation_id for i in db.scalars(select(CollectionItem))}) == 1


def test_daily_limit_waits_without_losing_candidate(pipeline, monkeypatch):
    _, sessions, _, _ = pipeline
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 1)
    discover(pipeline, monkeypatch, ("a", "b"))
    import_items(pipeline, monkeypatch, True)
    cw.reconcile()
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 1
        assert db.scalar(select(CollectionItem).where(CollectionItem.status == "budget_wait"))
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 2)
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 2


@pytest.mark.parametrize(
    "case,expected",
    [
        ("unknown", "needs_review"),
        ("old", "skipped"),
        ("future", "needs_review"),
        ("conflict", "needs_review"),
    ],
)
def test_dates_do_not_generate(pipeline, monkeypatch, case, expected):
    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    with sessions() as db:
        version = db.scalar(select(DocumentVersion))
        item = db.scalar(select(CollectionItem))
        if case == "unknown":
            version.published_date = None
        if case == "old":
            version.published_date -= timedelta(days=60)
            item.listed_date = version.published_date
        if case == "future":
            version.published_date += timedelta(days=1)
        if case == "conflict":
            item.listed_date -= timedelta(days=1)
        db.commit()
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(CollectionItem)).status == expected
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 0


def test_failure_pause_permissions_and_resume(pipeline, monkeypatch):
    client, sessions, ids, plan_id = pipeline
    run = client.post(f"/api/admin/collection/plans/{plan_id}/check").json()
    assert client.post(f"/api/admin/collection/plans/{plan_id}/check").json()["id"] == run["id"]

    def fail(*a, **k):
        raise ImportFailure("来源返回 HTTP 429")

    monkeypatch.setattr(cw, "download", fail)
    cw.collect_source.run(run["id"])
    with sessions() as db:
        assert db.get(CollectionRun, run["id"]).status == "failed"
        assert db.get(CollectionPlan, plan_id).consecutive_failures == 1
    client.post(f"/api/admin/collection/plans/{plan_id}/enabled", json={"enabled": False})
    assert client.post(f"/api/admin/collection/plans/{plan_id}/check").status_code == 409
    sign_in(client, "reader")
    assert client.get("/api/admin/collection/plans").status_code == 403
    assert (
        client.post("/api/admin/collection/plans", json={"name": "x", "config": config()}).status_code == 403
    )


def test_paused_source_does_not_call_model(pipeline, monkeypatch):
    client, sessions, _, plan_id = pipeline
    discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    cw.reconcile()
    client.post(f"/api/admin/collection/plans/{plan_id}/enabled", json={"enabled": False})
    monkeypatch.setattr("app.model_provider.run_codex", lambda *a: pytest.fail("paused model call"))
    with sessions() as db:
        tid = db.scalar(select(GenerationTask.id))
    worker.generate_article.run(tid)
    with sessions() as db:
        assert db.get(GenerationTask, tid).error_code == "collection_paused"


def test_queue_outage_recovery_and_duplicate_tick(pipeline, monkeypatch):
    _, sessions, _, _ = pipeline
    sent = []
    monkeypatch.setattr(cw, "dispatch_run", lambda x: sent.append(x) or False)
    cw.collection_tick.run()
    cw.collection_tick.run()
    assert len(set(sent)) == 1
    discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    pending = []
    monkeypatch.setattr(worker, "dispatch_generation", lambda x: pending.append(x) or False)
    cw.reconcile()
    cw.reconcile()
    assert len(pending) == 2 and len(set(pending)) == 1
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 1


def test_disabled_owner_and_old_list(pipeline, monkeypatch):
    client, sessions, ids, plan_id = pipeline
    discover(pipeline, monkeypatch)
    with sessions() as db:
        db.get(Member, ids["admin"]).active = False
        db.commit()
    import_items(pipeline, monkeypatch)
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 0


def test_manual_generation_retry_is_reflected_in_candidate(pipeline, monkeypatch):
    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    cw.reconcile()
    with sessions() as db:
        item = db.scalar(select(CollectionItem))
        task = db.get(GenerationTask, item.generation_id)
        task.status, task.error = "failed", "模型超时"
        db.commit()
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(CollectionItem)).status == "failed"
        task = db.scalar(select(GenerationTask))
        task.status, task.error = "queued", None
        db.commit()
    cw.reconcile()
    with sessions() as db:
        assert db.scalar(select(CollectionItem)).status == "generating"
        assert db.scalar(select(CollectionItem)).reason is None
        assert db.scalar(select(CollectionBudget)).reserved == 1


def test_configuration_change_preserves_discovered_snapshot(pipeline, monkeypatch):
    client, sessions, _, plan_id = pipeline
    discover(pipeline, monkeypatch)
    next_config = config(interval_minutes=720, keywords=["new scope"])
    response = client.put(
        f"/api/admin/collection/plans/{plan_id}",
        json={"name": "测试栏目", "config": next_config, "enabled": True},
    )
    assert response.status_code == 200
    with sessions() as db:
        assert db.get(CollectionPlan, plan_id).config["interval_minutes"] == 720
        assert db.scalar(select(CollectionItem)).config["interval_minutes"] == 360
    invalid = dict(next_config, link_selector="a[")
    assert (
        client.put(
            f"/api/admin/collection/plans/{plan_id}", json={"name": "测试栏目", "config": invalid}
        ).status_code
        == 422
    )


def test_arxiv_search_titles_and_rss_replacement_dates():
    cfg = config()
    cfg.update(
        adapter="html",
        allowed_path="/abs/",
        link_selector="li.arxiv-result p.list-title a",
        keywords=["time-series"],
        category="timeseries",
    )
    raw = b"""<li class="arxiv-result"><p class="list-title"><a href="https://arxiv.org/abs/2611.02802">arXiv:2611.02802</a></p><p class="title">Controlled time - series forecasting</p><span class="abstract-full">Synthetic sequences</span><p>Submitted 3 November, 2026</p></li>"""
    rows = c.extract_entries(raw, cfg, "https://arxiv.org/search/?query=time+series")
    assert len(rows) == 1 and rows[0]["relevant"]
    assert rows[0]["title"] == "Controlled time - series forecasting"
    assert rows[0]["listed_date"] is None
    cfg["adapter"] = "feed"
    raw = b"""<rss><channel><item><title>Old time-series paper revised today</title><link>https://arxiv.org/abs/2503.01036</link><guid>oai:arXiv.org:2503.01036v3</guid><pubDate>Tue, 03 Nov 2026 08:00:00 GMT</pubDate></item><item><title>External</title><link>https://evil.example/abs/123</link></item></channel></rss>"""
    rows = c.extract_entries(raw, cfg, "https://rss.arxiv.org/rss/cs.LG")
    assert len(rows) == 1
    assert rows[0]["url"] == "https://arxiv.org/abs/2503.01036v3"
    assert rows[0]["listed_date"] is None
    # A mismatched GUID must not substitute a different paper URL.
    rows = c.extract_entries(
        raw.replace(b"2503.01036v3", b"2410.12345v2"), cfg, "https://rss.arxiv.org/rss/cs.LG"
    )
    assert rows[0]["url"] == "https://arxiv.org/abs/2503.01036"


@pytest.mark.parametrize("task_status", ["queued", "processing", "succeeded", "failed"])
def test_import_retry_resumes_failed_item_without_reimport(pipeline, monkeypatch, task_status):
    _, sessions, _, _ = pipeline
    item_id = discover(pipeline, monkeypatch)[0]
    import_items(pipeline, monkeypatch)
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        item.status, item.reason = "failed", "公共 DNS 查询失败"
        task = db.get(ImportTask, item.import_id)
        task.status = task_status
        task_id = task.id
        db.commit()
    monkeypatch.setattr(settings, "generation_enabled", False)
    dispatched = []
    monkeypatch.setattr(worker, "dispatch", lambda value: dispatched.append(value))
    cw.reconcile()
    cw.reconcile()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 1
        assert item.import_id == task_id
        assert item.generation_id is None
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 0
        expected_status = {
            "queued": "importing",
            "processing": "importing",
            "succeeded": "ready",
            "failed": "failed",
        }
        assert item.status == expected_status[task_status]
        assert (task_id in dispatched) == (task_status == "queued")
        if task_status == "failed":
            assert item.reason == "公共 DNS 查询失败"


@pytest.mark.parametrize("adapter", ["feed", "html"])
def test_matching_entries_are_selected_before_listing_limit(adapter):
    rows = [
        ("general-a", "General news"),
        ("general-b", "Company news"),
        ("series-a", "Time series classification"),
        ("series-b", "Time series forecasting"),
        ("series-a", "Time series duplicate"),
    ]
    if adapter == "feed":
        raw = (
            "<rss><channel>"
            + "".join(
                f"<item><title>{title}</title><link>https://source.example/posts/{slug}</link></item>"
                for slug, title in rows
            )
            + "</channel></rss>"
        ).encode()
    else:
        raw = (
            "<article>"
            + "".join(f'<a href="/posts/{slug}">{title}</a>' for slug, title in rows)
            + "</article>"
        ).encode()
    cfg = config(keywords=["time series"], max_entries=2)
    cfg["adapter"] = adapter
    selected = c.extract_entries(raw, cfg, cfg["url"])
    assert [r["url"].rsplit("/", 1)[-1] for r in selected] == ["series-a", "series-b"]
    assert all(r["relevant"] for r in selected)
    cfg["max_entries"] = 3
    selected = c.extract_entries(raw, cfg, cfg["url"])
    assert [r["relevant"] for r in selected] == [True, True, False]
    assert selected[-1]["url"].endswith("general-a")
    cfg["keywords"] = []
    cfg["max_entries"] = 2
    selected = c.extract_entries(raw, cfg, cfg["url"])
    assert [r["url"].rsplit("/", 1)[-1] for r in selected] == ["general-a", "general-b"]


def test_taos_listing_date_is_scoped_to_its_own_article_card():
    from app.collection import extract_entries

    config = {
        "url": "https://www.taosdata.com/news",
        "adapter": "html",
        "link_selector": "h2 a",
        "allowed_path": "/news/",
        "keywords": ["工业"],
        "category": "platform",
        "publisher": "涛思数据",
        "nature": "vendor",
    }
    raw = b"""<div class="gb-query-loop-item"><h2><a href="/news/1.html">Industrial data</a></h2>
      <time class="published" datetime="2026-11-10T08:00:00+08:00"></time></div>
      <div class="gb-query-loop-item"><h2><a href="/news/2.html">Another product</a></h2>
      <time class="published" datetime="2025-01-01T08:00:00+08:00"></time></div>"""
    entries = extract_entries(raw, config, config["url"])
    assert str(entries[0]["listed_date"]) == "2026-11-10" and str(entries[1]["listed_date"]) == "2025-01-01"
    entries = extract_entries(raw, config, "https://another.example/news")
    assert all(e["listed_date"] is None for e in entries)
