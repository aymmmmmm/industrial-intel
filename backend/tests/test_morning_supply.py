from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import select

from app import collection, collection_worker, digests, morning_supply, worker
from app.config import settings
from app.models import (
    AuditEntry,
    Article,
    CollectionBudget,
    CollectionItem,
    CollectionPlan,
    CollectionRun,
    DigestSchedule,
    ImportTask,
    PublicationPolicy,
)
import test_publication

AT = datetime(2026, 11, 27, 6, 50, tzinfo=digests.TZ)


@pytest.fixture
def morning(admin, monkeypatch):
    client, sessions, ids = admin
    monkeypatch.setattr(settings, "collection_enabled", True)
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(settings, "morning_supply_enabled", True)
    monkeypatch.setattr(test_publication, "AT", AT)
    with sessions() as db:
        db.add(
            DigestSchedule(
                id="team",
                enabled=True,
                config=digests.ScheduleConfig().model_dump(),
                requested_by=ids["admin"],
                next_daily=AT.replace(hour=8, minute=30),
                next_weekly=AT.replace(hour=17, minute=0),
            )
        )
        db.add(
            PublicationPolicy(
                id="team", enabled=True, automatic_enabled=True, automatic_start_at=AT - timedelta(days=1)
            )
        )
        db.commit()
    return client, sessions, ids


def seed(db, ids, *, plan_enabled=True, failures=0):
    config = collection.PlanConfig(
        url="https://source.example/news",
        adapter="html",
        link_selector="article a",
        allowed_path="/posts/",
        category="analytics",
        publisher="测试厂商",
        nature="vendor",
        keywords=["industrial analytics release"],
    ).model_dump()
    plan = CollectionPlan(
        name="厂商公告",
        config=config,
        enabled=plan_enabled,
        requested_by=ids["admin"],
        next_check_at=AT + timedelta(hours=1),
        consecutive_failures=failures,
    )
    db.add(plan)
    db.flush()
    run = CollectionRun(
        plan_id=plan.id, config=config, status="succeeded", created_at=AT - timedelta(hours=3)
    )
    db.add(run)
    db.flush()
    return plan, run


def candidate(db, plan, run, name, title, **overrides):
    url = overrides.pop("url", f"https://source.example/posts/{name}")
    fields = {
        "status": "skipped",
        "reason": morning_supply.KEYWORD_SKIP_REASON,
        "listed_date": AT.date() - timedelta(days=1),
        "created_at": AT - timedelta(hours=3),
        "updated_at": AT - timedelta(hours=3),
    }
    row = CollectionItem(
        plan_id=plan.id,
        run_id=run.id,
        config=plan.config,
        identity_key=collection.identity(url),
        url=url,
        title=title,
        **{**fields, **overrides},
    )
    db.add(row)
    db.flush()
    return row


def latest_events(db):
    return db.scalars(select(AuditEntry).where(AuditEntry.action == morning_supply.ACTION)).all()


def test_scheduled_tick_promotes_one_qualified_original_and_preserves_import(morning, monkeypatch):
    _, sessions, ids = morning
    monkeypatch.setattr(collection_worker, "now", lambda: AT)
    monkeypatch.setattr(collection, "now", lambda: AT)
    imported = []
    monkeypatch.setattr(worker, "dispatch", imported.append)
    with sessions() as db:
        plan, run = seed(db, ids)
        picked = candidate(db, plan, run, "plant", "化工产线用软测量改善在线质量预测")
        backup = candidate(
            db,
            plan,
            run,
            "plant-2",
            "Production quality prediction in a chemical plant",
            listed_date=AT.date() - timedelta(days=2),
        )
        rejected = [
            candidate(db, plan, run, "webinar", "工业故障诊断培训报名", listed_date=AT.date()),
            candidate(
                db, plan, run, "finance", "Case study: process monitoring in Banking", listed_date=AT.date()
            ),
            candidate(db, plan, run, "old", "炼化故障诊断实践", listed_date=AT.date() - timedelta(days=8)),
            candidate(
                db, plan, run, "foreign", "工业设备预测性维护实践", url="https://else.example/posts/host"
            ),
        ]
        rejected_ids = [row.id for row in [backup, *rejected]]
        picked_id = picked.id
        db.commit()
        assert morning_supply.inspect_supply(db, AT)["item_id"] == picked_id
        assert not latest_events(db)
        assert picked.status == "skipped"

    collection_worker.collection_tick.run()
    collection_worker.collection_tick.run()
    with sessions() as db:
        item = db.get(CollectionItem, picked_id)
        assert item.status == "importing" and item.import_id
        original = db.get(CollectionRun, item.run_id).config
        assert item.config["category"] == original["category"]
        assert item.config["lookback_days"] == original["lookback_days"]
        assert "相近主题" in item.config["morning_fallback"]
        assert item.config["morning_fallback_day"] == AT.date().isoformat()
        assert set(imported) == {item.import_id}
        task = db.scalars(select(ImportTask)).one()
        assert task.url == item.url and task.id == item.import_id
        assert all(db.get(CollectionItem, row_id).status == "skipped" for row_id in rejected_ids)
        decision = latest_events(db)[0].details
        assert decision["status"] == "promoted" and decision["item_id"] == item.id
        assert decision["day"] == AT.date().isoformat()
        assert len(latest_events(db)) == 1


def test_waiting_failure_is_rechecked_and_budget_has_distinct_state(morning):
    _, sessions, ids = morning
    with sessions() as db:
        plan, run = seed(db, ids)
        candidate(db, plan, run, "fallback", "Industrial plant process monitoring case study")
        task = ImportTask(
            url="https://source.example/posts/direct",
            requested_by=ids["admin"],
            request_key="pending-import",
            created_at=AT - timedelta(minutes=30),
        )
        db.add(task)
        db.flush()
        candidate(
            db, plan, run, "direct", "Industrial analytics release", status="importing", import_id=task.id
        )
        db.commit()
        assert morning_supply.prepare(db, AT)["status"] == "waiting"
        db.commit()
        assert morning_supply.prepare(db, AT)["status"] == "waiting"
        db.commit()
        assert len(latest_events(db)) == 1
        task.status = "failed"
        full = CollectionBudget(day=AT.date(), reserved=collection.daily_limit(db))
        db.add(full)
        db.commit()
        assert morning_supply.inspect_supply(db, AT)["status"] == "budget"
        full.reserved -= 1
        db.commit()
        last_slot = morning_supply.inspect_supply(db, AT)
        assert last_slot["status"] == "budget" and "留给普通稿" in last_slot["message"]
        full.reserved -= 1
        db.commit()
        assert morning_supply.prepare(db, AT + timedelta(minutes=1))["status"] == "promoted"
        db.commit()
        assert len(latest_events(db)) == 2


def test_scope_and_source_error_are_visible(morning):
    _, sessions, ids = morning
    with sessions() as db:
        plan, run = seed(db, ids, failures=1)
        candidate(db, plan, run, "ignored", "工厂招聘工业故障诊断工程师")
        db.commit()
        for at in (AT.replace(minute=44), AT.replace(hour=7, minute=15), AT + timedelta(days=1)):
            assert morning_supply.prepare(db, at)["status"] == "outside_window"
        assert not latest_events(db)
        assert morning_supply.inspect_supply(db, AT)["status"] == "source_error"
        plan.consecutive_failures = 0
        assert morning_supply.inspect_supply(db, AT)["status"] == "no_candidate"
        db.get(PublicationPolicy, "team").enabled = False
        assert morning_supply.inspect_supply(db, AT)["status"] == "inactive"


@pytest.mark.parametrize("age", [7, 8])
def test_actual_approved_draft_counts_as_ready_only_if_recent(morning, parsed, age):
    _, sessions, _ = morning
    client, _, _, _, evidence = parsed
    test_publication.create(client, evidence["id"], "approved draft", age=age)
    with sessions() as db:
        result = morning_supply.inspect_supply(db, AT)
        if age == 7:
            assert result["status"] == "ready" and result["stage"] == "ready_to_publish"
        else:
            assert result["status"] == "no_candidate"


@pytest.mark.parametrize("age", [7, 8])
def test_actual_published_source_counts_only_if_recent_and_before_cutoff(morning, parsed, age):
    _, sessions, _ = morning
    client, _, _, _, evidence = parsed
    article = test_publication.create(client, evidence["id"], "published article", age=age, approve=False)
    response = client.post(
        f"/api/admin/articles/{article['id']}/publish",
        json={"expected_revision": article["revision"], "evidence_reviewed": True},
    )
    assert response.status_code == 200
    with sessions() as db:
        obj = db.get(Article, article["id"])
        obj.first_published_at = AT - timedelta(hours=1)
        entry = db.scalar(select(AuditEntry).where(AuditEntry.action == "article.publish"))
        entry.created_at = obj.first_published_at
        result = morning_supply.inspect_supply(db, AT)
        if age == 7:
            assert result["status"] == "ready" and result["stage"] == "published"
        else:
            assert result["status"] == "no_candidate"
        entry.created_at = AT.replace(hour=8, minute=30)
        assert morning_supply.inspect_supply(db, AT)["status"] == "no_candidate"


def test_postgres_prepare_serializes_competing_checks(morning):
    _, sessions, ids = morning
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    with sessions() as db:
        plan, run = seed(db, ids)
        for index in range(2):
            candidate(db, plan, run, f"plant-{index}", f"工厂故障诊断技术案例 {index}")
        db.commit()
    start = Barrier(2)

    def prepare():
        with sessions() as db:
            start.wait(timeout=5)
            result = morning_supply.prepare(db, AT)
            db.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = [pool.submit(prepare) for _ in range(2)]
        decisions = [report.result(timeout=10) for report in reports]
    assert {r["status"] for r in decisions} == {"promoted"}
    assert len({r["item_id"] for r in decisions}) == 1
    with sessions() as db:
        assert len(latest_events(db)) == 1
        assert len(db.scalars(select(CollectionItem).where(CollectionItem.status == "discovered")).all()) == 1
