from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import select

from app import (
    automatic_publication,
    auxiliary_review,
    collection,
    collection_worker,
    digest_worker,
    digests,
    morning_supply,
    publication,
    worker,
)
from app.codex_provider import GenerationFailure
from app.config import settings
from app.extraction import ImportFailure
from app.models import (
    Article,
    ArticleVersion,
    AuditEntry,
    CollectionBudget,
    CollectionItem,
    CollectionPlan,
    CollectionRun,
    DigestIssue,
    DigestSchedule,
    DocumentVersion,
    GenerationTask,
    ImportTask,
    Member,
)
from conftest import HTML
from test_morning_supply import AT, candidate, seed
from test_morning_supply import morning as configured_morning  # noqa: F401
from test_publication import create


pytestmark = pytest.mark.usefixtures("configured_morning")


@pytest.fixture
def clock(monkeypatch):
    current = AT

    def now():
        return current

    def set_time(at):
        nonlocal current
        current = at

    for module in (collection, collection_worker, digest_worker, digests, worker):
        monkeypatch.setattr(module, "now", now)
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: True)
    return set_time


def promote(db, ids):
    plan, run = seed(db, ids)
    item = candidate(db, plan, run, "fallback", "化工产线用软测量改善在线质量预测")
    decision = morning_supply.prepare(db, AT)
    assert decision["status"] == "promoted"
    assert decision["item_id"] == item.id
    db.commit()
    return plan, run, item


def import_original(sessions, item_id):
    with sessions() as db:
        import_id = db.get(CollectionItem, item_id).import_id
        assert db.get(ImportTask, import_id).status == "queued"
    worker.import_document.run(import_id)
    with sessions() as db:
        assert db.get(ImportTask, import_id).status == "succeeded"


@pytest.mark.parametrize("direct_ready_together", [True, False], ids=["same-pool", "direct-arrives-later"])
def test_last_generation_slot_depends_on_when_direct_original_is_ready(
    admin, clock, monkeypatch, direct_ready_together
):
    _, sessions, ids = admin
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 2)
    waiting_workers = []

    def record_retry(*, args, countdown, retry):
        waiting_workers.append((args, countdown))

    monkeypatch.setattr(digest_worker.generate_digest, "apply_async", record_retry)
    monkeypatch.setattr(auxiliary_review.run_review, "apply_async", record_retry)

    def download(url, *, origin=None):
        published = AT.date() - timedelta(days=1)
        slug = url.rsplit("/", 1)[-1]
        html = HTML.replace(
            b"<head>", f'<head><meta property="article:published_time" content="{published}">'.encode()
        ).replace(b"Bearing study", f"Chemical plant case {slug}".encode())
        return html, "text/html", url

    def failed_generation(task, directory):
        digest_worker.generate_digest.run("weekly")
        auxiliary_review.run_review.run("review")
        raise GenerationFailure("simulated_failure", "相近主题生成失败")

    monkeypatch.setattr(worker, "download", download)
    monkeypatch.setattr(worker, "run_generation", failed_generation)
    with sessions() as db:
        plan, run, fallback = promote(db, ids)
        plan_id, run_id, fallback_id = plan.id, run.id, fallback.id
        if direct_ready_together:
            db.add(CollectionBudget(day=AT.date(), reserved=1))
            db.commit()

    collection_worker.reconcile()
    if not direct_ready_together:
        import_original(sessions, fallback_id)
        collection_worker.reconcile()
        with sessions() as db:
            fallback_generation = db.get(CollectionItem, fallback_id).generation_id
            queued = db.get(GenerationTask, fallback_generation)
            assert queued.status == "queued"
            assert queued.source_snapshot["category"] == "application"
        worker.generate_article.run(fallback_generation)
        clock(AT + timedelta(minutes=1))

    with sessions() as db:
        direct = candidate(
            db,
            db.get(CollectionPlan, plan_id),
            db.get(CollectionRun, run_id),
            "direct",
            "Industrial analytics release",
            status="discovered",
            reason=None,
        )
        direct_id = direct.id
        db.commit()
    collection_worker.reconcile()
    if direct_ready_together:
        import_original(sessions, fallback_id)
    import_original(sessions, direct_id)
    collection_worker.reconcile()

    with sessions() as db:
        fallback = db.get(CollectionItem, fallback_id)
        direct = db.get(CollectionItem, direct_id)
        assert db.get(CollectionBudget, AT.date()).reserved == 2
        assert direct.status == "generating" and direct.generation_id
        assert db.get(GenerationTask, direct.generation_id).source_snapshot["category"] == "analytics"
        if direct_ready_together:
            assert fallback.status == "budget_wait" and fallback.generation_id is None
        else:
            assert fallback.generation_id == fallback_generation
            assert db.get(GenerationTask, fallback_generation).error_code == "simulated_failure"
            assert waiting_workers == [(["weekly"], 15), (["review"], 15)]


def test_switch_off_pauses_unstarted_work_and_duplicate_preserves_original_classification(
    admin, clock, monkeypatch
):
    _, sessions, ids = admin
    with sessions() as db:
        plan, run, item = promote(db, ids)
        plan_id, run_id, item_id, original_url = plan.id, run.id, item.id, item.url
        backup = candidate(db, plan, run, "backup", "工厂设备故障诊断案例")
        backup_id = backup.id
        db.commit()

    def unavailable_original(url, *, origin=None):
        raise ImportFailure("原文当前无法获取")

    monkeypatch.setattr(settings, "morning_supply_enabled", False)
    monkeypatch.setattr(worker, "download", unavailable_original)
    collection_worker.collection_tick.run()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        assert item.status == "discovered" and item.import_id is None
        assert item.config["category"] == "analytics"
        assert item.config["lookback_days"] == 30
        assert item.config["morning_fallback"]
        assert item.config["morning_fallback_day"] == AT.date().isoformat()

    monkeypatch.setattr(settings, "morning_supply_enabled", True)
    clock(AT + timedelta(minutes=1))
    collection_worker.collection_tick.run()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        import_id = item.import_id
        assert item.status == "importing" and import_id
        assert db.get(ImportTask, import_id).request_key.startswith(collection.MORNING_IMPORT_PREFIX)

    worker.import_document.run(import_id)
    collection_worker.reconcile()
    clock(AT + timedelta(minutes=2))
    collection_worker.collection_tick.run()
    with sessions() as db:
        assert db.get(CollectionItem, backup_id).status == "skipped"
        assert db.get(CollectionItem, item_id).status == "failed"
        original_run = db.get(CollectionRun, run_id)
        repeated = CollectionRun(plan_id=plan_id, config=original_run.config, status="succeeded")
        db.add(repeated)
        db.flush()
        listing = b'<article><a href="/posts/fallback">Industrial analytics release</a></article>'
        rows = collection.extract_entries(listing, repeated.config, repeated.config["url"])
        assert [(row["url"], row["relevant"]) for row in rows] == [(original_url, True)]
        collection.record_entries(db, repeated, rows)
        assert repeated.duplicates == 1
        db.commit()

    with sessions() as db:
        item = db.scalar(select(CollectionItem).where(CollectionItem.url == original_url))
        assert item.id == item_id and item.run_id == run_id
        assert item.status == "failed" and item.config["category"] == "analytics"
        assert item.config["morning_fallback"]


@pytest.mark.parametrize("reason", ["disabled", "expired", "legacy"])
def test_stopped_fallback_keeps_verified_original_for_manual_generation(admin, clock, monkeypatch, reason):
    client, sessions, ids = admin
    with sessions() as db:
        _, _, item = promote(db, ids)
        item_id = item.id
    published = AT.date() - timedelta(days=1)
    raw = HTML.replace(
        b"<head>", f'<head><meta property="article:published_time" content="{published}">'.encode()
    )

    def download(url, **kwargs):
        if reason == "disabled":
            with sessions() as db:
                item = db.get(CollectionItem, item_id)
                assert db.get(ImportTask, item.import_id).status == "processing"
            monkeypatch.setattr(settings, "morning_supply_enabled", False)
        return raw, "text/html", url

    monkeypatch.setattr(worker, "download", download)
    collection_worker.reconcile()
    import_original(sessions, item_id)
    if reason == "expired":
        clock(AT + timedelta(days=1))
    elif reason == "legacy":
        with sessions() as db:
            item = db.get(CollectionItem, item_id)
            item.config = {key: value for key, value in item.config.items() if key != "morning_fallback_day"}
            db.commit()

    collection_worker.reconcile()
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        imported = db.get(ImportTask, item.import_id)
        document_version_id = imported.version_id
        assert item.status == "ready" and item.generation_id is None
        assert "晨间补位" in item.reason
        assert imported.status == "succeeded" and db.get(DocumentVersion, document_version_id)
        assert not db.scalars(select(CollectionBudget)).all()

    response = client.post(
        "/api/admin/collection/batch", json={"request_key": "manual-review", "item_ids": [item_id]}
    )
    assert response.status_code == 202, response.text
    decision = response.json()["items"][0]
    assert decision["status"] == "generating", decision
    with sessions() as db:
        task = db.get(GenerationTask, decision["generation_id"])
        assert task.document_version_id == document_version_id
        assert task.source_snapshot["category"] == "application"
        assert not task.source_snapshot["morning_fallback_automatic"]
        assert not db.scalars(select(CollectionBudget)).all()


@pytest.mark.parametrize("stage", ["import", "generation"])
def test_queued_automatic_task_does_not_start_next_day_but_explicit_retry_can(
    admin, clock, monkeypatch, stage
):
    client, sessions, ids = admin
    with sessions() as db:
        _, _, item = promote(db, ids)
        item_id = item.id
    published = AT.date() - timedelta(days=1)
    raw = HTML.replace(
        b"<head>", f'<head><meta property="article:published_time" content="{published}">'.encode()
    )
    started = []

    def download(url, **kwargs):
        started.append("import")
        return raw, "text/html", url

    def simulate_generation(task, directory):
        started.append("generation")
        raise GenerationFailure("simulated_failure", "人工任务已启动")

    monkeypatch.setattr(worker, "download", download)
    monkeypatch.setattr(worker, "run_generation", simulate_generation)
    collection_worker.reconcile()
    if stage == "generation":
        import_original(sessions, item_id)
        collection_worker.reconcile()
        started.clear()
        task_model, run, endpoint = GenerationTask, worker.generate_article.run, "generations"
    else:
        task_model, run, endpoint = ImportTask, worker.import_document.run, "imports"
    with sessions() as db:
        item = db.get(CollectionItem, item_id)
        task_id = item.generation_id if stage == "generation" else item.import_id
        assert db.get(task_model, task_id).status == "queued"

    next_day = AT + timedelta(days=1)
    clock(next_day)
    run(task_id)
    assert started == []
    with sessions() as db:
        task = db.get(task_model, task_id)
        assert task.status == "failed" and task.attempts == 0
        assert "补位日期" in task.error
        assert not db.get(CollectionBudget, next_day.date())

    response = client.post(f"/api/admin/{endpoint}/{task_id}/retry")
    assert response.status_code == 200, response.text
    run(task_id)
    assert started == [stage]
    with sessions() as db:
        task = db.get(task_model, task_id)
        assert task.attempts == 1
        assert not db.get(CollectionBudget, next_day.date())


def test_only_normal_generation_can_reserve_when_daily_limit_is_one(admin, clock, monkeypatch):
    _, sessions, _ = admin
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 1)
    with sessions() as db:
        assert morning_supply.inspect_supply(db, AT)["status"] == "budget"
        assert not collection.reserve_generation(db, morning_fallback=True)
        assert not db.get(CollectionBudget, AT.date())
        assert collection.reserve_generation(db)
        assert not collection.reserve_generation(db)
        assert db.get(CollectionBudget, AT.date()).reserved == 1


def test_concurrent_first_reservations_leave_one_for_normal_generation(admin, clock, monkeypatch):
    _, sessions, _ = admin
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 2)
    start = Barrier(2)

    def reserve():
        with sessions() as db:
            start.wait(timeout=10)
            result = collection.reserve_generation(db, morning_fallback=True)
            db.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        requests = [pool.submit(reserve) for _ in range(2)]
        assert sorted(request.result(timeout=20) for request in requests) == [False, True]
    with sessions() as db:
        assert not collection.reserve_generation(db, morning_fallback=True)
        assert collection.reserve_generation(db)
        assert not collection.reserve_generation(db)
        assert db.get(CollectionBudget, AT.date()).reserved == 2


def execute_at(db, at, *, manual=False):
    published = publication.execute(db, at, manual=manual)["published"]
    entries = db.scalars(
        select(AuditEntry).where(AuditEntry.action == "article.publish", AuditEntry.target_id.in_(published))
    )
    for entry in entries:
        entry.created_at = at
    db.commit()
    return published


def source_ids(db, kind, date):
    start, end = digests.period(kind, date, digests.ScheduleConfig())
    return {article["id"] for article in digests.select_snapshot(db, kind, start, end)["articles"]}


def test_last_scheduled_publication_slot_is_available_when_later_direct_article_is_ready(parsed, clock):
    client, sessions, _, _, evidence = parsed
    first = create(client, evidence["id"], "direct-first")
    second = create(client, evidence["id"], "direct-second")
    fallback = create(client, evidence["id"], "fallback-takes-slot", fallback=True)
    friday = AT.replace(hour=8, minute=0)
    with sessions() as db:
        assert set(execute_at(db, friday)) == {first["id"], second["id"]}

    later = create(client, evidence["id"], "direct-later")
    monday = friday + timedelta(days=3)
    clock(monday + timedelta(hours=1))
    with sessions() as db:
        assert execute_at(db, friday + timedelta(minutes=1)) == [later["id"]]
        assert db.get(Article, fallback["id"]).status == "draft"
        assert execute_at(db, monday) == [fallback["id"]]
        assert source_ids(db, "daily", friday.date()) == {first["id"], second["id"], later["id"]}
        assert source_ids(db, "daily", monday.date()) == {fallback["id"]}


def test_late_fallback_misses_filled_catchup_and_moves_to_next_daily_and_weekly(parsed, clock):
    client, sessions, ids, _, evidence = parsed
    cutoff = AT.replace(hour=8, minute=30)
    clock(cutoff)
    config = digests.ScheduleConfig()
    with sessions() as db:
        admin = db.get(Member, ids["admin"])
        start, end = digests.period("daily", cutoff.date(), config)
        _, scheduled = digests.create_issue(db, "daily", start, end, admin, automatic=True)
        assert scheduled.status == "empty"
        db.commit()

    at_cutoff = create(client, evidence["id"], "at-cutoff")
    with sessions() as db:
        assert execute_at(db, cutoff) == [at_cutoff["id"]]
        assert source_ids(db, "daily", cutoff.date()) == set()
        clock(cutoff + timedelta(minutes=5))
        schedule = db.get(DigestSchedule, "team")
        admin = db.get(Member, ids["admin"])
        digest_worker.catchup_daily(db, schedule, admin, config)
        db.commit()
        interim = db.scalars(select(DigestIssue).where(DigestIssue.edition == "interim")).one()
        interim_id = interim.id
        interim_task = digests.latest_task(db, interim)
        assert [article["id"] for article in interim_task.source_snapshot["articles"]] == [at_cutoff["id"]]

    fallback = create(client, evidence["id"], "fallback-after-weekly-cutoff", fallback=True)
    late = cutoff.replace(hour=17, minute=5)
    clock(late + timedelta(minutes=1))
    with sessions() as db:
        assert execute_at(db, late) == [fallback["id"]]
        digest_worker.catchup_daily(db, db.get(DigestSchedule, "team"), db.get(Member, ids["admin"]), config)
        db.commit()
        assert db.scalars(select(DigestIssue.id).where(DigestIssue.edition == "interim")).all() == [
            interim_id
        ]
        assert source_ids(db, "daily", cutoff.date()) == set()
        assert source_ids(db, "weekly", cutoff.date()) == {at_cutoff["id"]}

        next_weekly = cutoff + timedelta(days=7, hours=12)
        clock(next_weekly)
        assert fallback["id"] in source_ids(db, "daily", (cutoff + timedelta(days=3)).date())
        assert source_ids(db, "weekly", next_weekly.date()) == {fallback["id"]}


def test_queued_import_with_no_progress_blocks_backup_until_window_closes(admin):
    _, sessions, ids = admin
    with sessions() as db:
        plan, run = seed(db, ids)
        backup = candidate(db, plan, run, "backup", "工厂设备故障诊断案例")
        queued = ImportTask(
            url="https://source.example/posts/stale",
            requested_by=ids["admin"],
            request_key="stale-import",
            created_at=AT - timedelta(hours=11),
        )
        db.add(queued)
        db.flush()
        candidate(
            db, plan, run, "stale", "Industrial analytics release", status="importing", import_id=queued.id
        )
        db.commit()

        last_minute = AT.replace(hour=7, minute=14)
        for at in (AT, last_minute):
            observation = morning_supply.prepare(db, at)
            assert observation["status"] == "waiting"
            assert queued.started_at is None
            assert backup.status == "skipped"

        queued.status = "failed"
        assert morning_supply.prepare(db, last_minute + timedelta(minutes=1))["status"] == "outside_window"
        assert backup.status == "skipped"


def test_ready_morning_can_fail_publication_after_another_frozen_source_changes(parsed, clock):
    client, sessions, ids, _, evidence = parsed
    good = create(client, evidence["id"], "stable-at-cutoff")
    changed = create(client, evidence["id"], "changed-after-cutoff")
    config = digests.ScheduleConfig()
    cutoff = digests.cutoff(AT.date(), "daily", config)
    with sessions() as db:
        assert set(execute_at(db, AT - timedelta(minutes=5), manual=True)) == {good["id"], changed["id"]}
        assert morning_supply.inspect_supply(db, AT)["status"] == "ready"
        clock(cutoff)
        admin = db.get(Member, ids["admin"])
        start, end = digests.period("daily", AT.date(), config)
        issue, task = digests.create_issue(db, "daily", start, end, admin, automatic=True)
        version = digests.latest_version(db, issue)
        assert task.status == "succeeded"
        assert {article["id"] for article in task.source_snapshot["articles"]} == {good["id"], changed["id"]}
        assert automatic_publication.digest_state(db, issue, version)["ready"]

        changed_article = db.get(Article, changed["id"])
        old = publication.latest_version(db, changed_article)
        revised = ArticleVersion(
            article_id=changed_article.id,
            number=old.number + 1,
            content={**old.content, "title": "修订后的标题"},
            author_id=admin.id,
        )
        db.add(revised)
        db.flush()
        publication.publish_version(db, changed_article, revised, admin, cutoff + timedelta(minutes=1))
        db.flush()

        state = automatic_publication.digest_state(db, issue, version)
        assert not state["ready"]
        assert "来源已有其他发布版本" in state["reason"]
        assert automatic_publication.publish_digests(db, cutoff + timedelta(minutes=2)) == []
        assert db.get(Article, good["id"]).status == "published"
        assert issue.status == "draft"


def test_two_official_accounts_of_same_event_can_both_reserve_generation(admin, clock, monkeypatch):
    _, sessions, ids = admin
    monkeypatch.setattr(settings, "collection_daily_generation_limit", 3)
    with sessions() as db:
        plan, _, supplier = promote(db, ids)
        customer_plan = CollectionPlan(
            name="试点工厂官网",
            config={**plan.config, "url": "https://customer.example/news", "publisher": "试点工厂"},
            enabled=True,
            requested_by=ids["admin"],
        )
        db.add(customer_plan)
        db.flush()
        customer_run = CollectionRun(
            plan_id=customer_plan.id, config=customer_plan.config, status="succeeded"
        )
        db.add(customer_run)
        db.flush()
        customer = candidate(
            db,
            customer_plan,
            customer_run,
            "river",
            "River Refinery Starts Line 4 Quality Monitoring Pilot",
            url="https://customer.example/posts/river",
            status="discovered",
            reason=None,
        )
        supplier_id, customer_id = supplier.id, customer.id
        pages = {
            supplier.url: (
                supplier.title,
                "11 月 26 日 River 炼厂 4 号线投用软测量试点，监测反应器来料质量。",
            ),
            customer.url: (
                customer.title,
                "A new quality sensor went live on River Refinery Line 4 on Nov 26.",
            ),
        }
        db.commit()

    def download(url, *, origin=None):
        title, body = pages[url]
        published = AT.date() - timedelta(days=1)
        html = (
            f'<html><head><title>{title}</title><meta property="article:published_time" content="{published}">'
            f"</head><article><h1>{title}</h1><p>{body}</p></article></html>"
        )
        return html.encode(), "text/html", url

    monkeypatch.setattr(worker, "download", download)
    collection_worker.reconcile()
    import_original(sessions, supplier_id)
    import_original(sessions, customer_id)
    collection_worker.reconcile()
    with sessions() as db:
        supplier = db.get(CollectionItem, supplier_id)
        customer = db.get(CollectionItem, customer_id)
        assert supplier.status == customer.status == "generating"
        assert supplier.generation_id and customer.generation_id
        assert supplier.generation_id != customer.generation_id
        assert db.get(CollectionBudget, AT.date()).reserved == 2
