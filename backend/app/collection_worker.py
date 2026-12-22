"""Celery tasks for fixed-source checks and durable pipeline reconciliation."""

import fcntl
import hashlib
import logging
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from . import collection, collection_selection as selection, worker
from .config import settings
from .extraction import download, ImportFailure
from .models import (
    CollectionItem,
    CollectionBudget,
    CollectionPlan,
    CollectionRun,
    DocumentVersion,
    GenerationTask,
    ImportTask,
    now,
)

logger = logging.getLogger(__name__)


def dispatch_run(run_id):
    try:
        collect_source.apply_async(args=[run_id], retry=False)
        return True
    except Exception:
        logger.warning("Collection dispatch unavailable; run remains queued", exc_info=True)
        return False


@worker.celery.task(name="industrial_intel.collect_source")
def collect_source(run_id):
    with worker.SessionLocal() as db:
        run = db.scalar(select(CollectionRun).where(CollectionRun.id == run_id).with_for_update())
        if not run or run.status != "queued":
            return
        plan = db.get(CollectionPlan, run.plan_id)
        if not settings.collection_enabled or not plan.enabled or not collection.valid_owner(db, plan):
            run.status, run.error, run.finished_at = "cancelled", "采集或提交管理员已停用", now()
            db.commit()
            return
        run.status, run.started_at = "processing", now()
        config = run.config
        db.commit()
    try:
        raw, _, final_url = download(config["url"], allow_feed=True)
        entries = collection.extract_entries(raw, config, final_url)
        directory = settings.data_dir / "collections"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (hashlib.sha256(raw).hexdigest() + ".source")
        path.write_bytes(raw)
        # Concurrent sources can discover the same URL. Retry only the database save, never download/model.
        for attempt in range(2):
            try:
                with worker.SessionLocal() as db:
                    run = db.scalar(select(CollectionRun).where(CollectionRun.id == run_id).with_for_update())
                    if run.status != "processing":
                        return
                    collection.record_entries(db, run, [dict(e) for e in entries])
                    run.raw_path = str(path.relative_to(settings.data_dir))
                    run.status, run.finished_at = "succeeded", now()
                    plan = db.get(CollectionPlan, run.plan_id)
                    plan.last_success_at, plan.consecutive_failures = now(), 0
                    db.commit()
                break
            except IntegrityError:
                if attempt:
                    raise
    except Exception as exc:
        logger.exception("Collection failed for %s", run_id)
        with worker.SessionLocal() as db:
            run = db.scalar(select(CollectionRun).where(CollectionRun.id == run_id).with_for_update())
            if run.status == "processing":
                run.status, run.finished_at = "failed", now()
                run.error = (
                    str(exc) if isinstance(exc, ImportFailure) else "栏目读取或保存失败，请检查采集日志"
                )
                plan = db.get(CollectionPlan, run.plan_id)
                plan.consecutive_failures += 1
                plan.next_check_at = now() + timedelta(
                    minutes=min(10080, config["interval_minutes"] * 2 ** min(plan.consecutive_failures, 4))
                )
                db.commit()


def pending_items():
    published = DocumentVersion.published_date
    waiting_for_generation = and_(CollectionItem.generation_id.is_(None), ImportTask.status == "succeeded")
    ranked = (
        select(
            CollectionItem.id,
            published.label("published"),
            func.row_number()
            .over(
                partition_by=(CollectionItem.config["publisher"].as_string(), waiting_for_generation),
                order_by=(published.desc().nulls_last(), CollectionItem.created_at, CollectionItem.id),
            )
            .label("source_position"),
        )
        .join(CollectionPlan, CollectionItem.plan_id == CollectionPlan.id)
        .outerjoin(ImportTask, CollectionItem.import_id == ImportTask.id)
        .outerjoin(DocumentVersion, ImportTask.version_id == DocumentVersion.id)
        .where(
            CollectionPlan.enabled.is_(True),
            or_(
                CollectionItem.status.in_(["discovered", "importing", "ready", "budget_wait", "generating"]),
                and_(
                    CollectionItem.status == "failed",
                    CollectionItem.generation_id.is_(None),
                    CollectionItem.import_id.in_(
                        select(ImportTask.id)
                        .correlate(None)
                        .where(ImportTask.status.in_(["queued", "processing", "succeeded"]))
                    ),
                ),
                and_(
                    CollectionItem.status == "failed",
                    CollectionItem.generation_id.in_(
                        select(GenerationTask.id).where(
                            GenerationTask.status.in_(["queued", "processing", "succeeded"])
                        )
                    ),
                ),
            ),
        )
        .subquery()
    )
    return (
        select(CollectionItem)
        .join(ranked, ranked.c.id == CollectionItem.id)
        .order_by(
            ranked.c.source_position,
            ranked.c.published.desc().nulls_last(),
            CollectionItem.created_at,
            CollectionItem.id,
        )
        .limit(300)
        .with_for_update(of=CollectionItem, skip_locked=True)
    )


def prioritized_items(db, at, history, candidates):
    day = at.astimezone(selection.BEIJING).date()
    budget = db.get(CollectionBudget, day)
    remaining = collection.daily_limit(db) - (budget.reserved if budget else 0)
    picked = set()
    queue = list(candidates.values())
    initial_total = sum(history.by_category.values())
    while queue and sum(history.by_category.values()) - initial_total < remaining:
        pick = next(selection.ranked_candidates(queue, at, history, limit=1), None)
        if not pick:
            break
        query = select(CollectionItem).where(CollectionItem.id == pick.id).with_for_update(skip_locked=True)
        item = db.scalar(query)
        if item:
            picked.add(pick.id)
            yield item
        # Only a successful reservation updates category counts and excludes other links to that event.
        queue = [c for c in queue if c.id != pick.id]
    for item in db.scalars(pending_items()):
        if item.id not in picked:
            yield item


def reconcile():
    imports, generations = set(), set()
    with worker.SessionLocal() as db:
        at = now()
        history = selection.selection_history(db, at)
        candidates = {c.id: c for c in selection.available(db, at)}
        daily_limit = collection.daily_limit(db)
        counts = {}
        for item in prioritized_items(db, at, history, candidates):
            plan = db.get(CollectionPlan, item.plan_id)
            member = collection.valid_owner(db, plan)
            if not plan.enabled or not member:
                continue
            if item.status == "discovered" and not collection.morning_fallback_hold(item.config, at):
                count = counts.setdefault(plan.id, 0)
                if count >= plan.config["max_imports"]:
                    continue
                counts[plan.id] += 1
            if item.status == "failed":
                # A manually retried task resumes its item without another download or model call.
                item.status = "generating" if item.generation_id else "importing"
                item.reason = None
            try:
                with db.begin_nested():
                    candidate = candidates.get(item.id)
                    owner = (
                        next(
                            (
                                history.event_owners[k]
                                for k in candidate.event_keys
                                if k in history.event_owners
                            ),
                            None,
                        )
                        if candidate
                        else None
                    )
                    new_imports, new_generations = collection.advance_item(
                        db,
                        item,
                        plan,
                        member,
                        event_owner=owner,
                        preserve_diversity_slot=selection.preserve_diversity_slot(
                            candidate, at, history, daily_limit
                        ),
                    )
                if candidate and item.generation_id:
                    for key in candidate.event_keys:
                        history.event_owners.setdefault(key, item.id)
                    if new_generations:
                        history.by_category[candidate.category] += 1
                        history.by_publisher[candidate.publisher] += 1
                imports.update(new_imports)
                generations.update(new_generations)
                if item.import_id and item.status == "importing":
                    task = db.get(ImportTask, item.import_id)
                    if task.status == "queued":
                        imports.add(task.id)
                if item.generation_id and item.status == "generating":
                    task = db.get(GenerationTask, item.generation_id)
                    if task.status == "queued":
                        generations.add(task.id)
            except IntegrityError:
                # Another worker reserved this identity; reconcile its committed result next minute.
                continue
            except Exception:
                logger.exception("Candidate reconciliation failed for %s", item.id)
                item.status, item.reason = "failed", "候选处理失败，请检查日志后重试"
        db.commit()
    for task_id in imports:
        worker.dispatch(task_id)
    for task_id in generations:
        worker.dispatch_generation(task_id)


@worker.celery.task(name="industrial_intel.collection_tick", soft_time_limit=100, time_limit=120)
def collection_tick():
    if not settings.collection_enabled:
        return
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with (settings.data_dir / "collection.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        with worker.SessionLocal() as db:
            stale = db.scalars(
                select(CollectionRun)
                .where(
                    CollectionRun.status == "processing",
                    CollectionRun.started_at < now() - timedelta(minutes=5),
                )
                .with_for_update()
            ).all()
            for run in stale:
                run.status, run.error, run.finished_at = "failed", "执行中断，等待下一次检查或手动检查", now()
                db.get(CollectionPlan, run.plan_id).consecutive_failures += 1
            plans = db.scalars(
                select(CollectionPlan)
                .where(
                    CollectionPlan.enabled.is_(True),
                    CollectionPlan.next_check_at <= now(),
                    CollectionPlan.config["adapter"].as_string() != "discovery",
                )
                .with_for_update(skip_locked=True)
            ).all()
            for plan in plans:
                if collection.valid_owner(db, plan):
                    collection.make_run(db, plan)
            db.commit()
            pending = db.scalars(select(CollectionRun.id).where(CollectionRun.status == "queued")).all()
            # Completed imports remain durable even if the worker stops before the next pipeline tick.
            db.execute(
                update(ImportTask)
                .where(
                    ImportTask.status == "processing", ImportTask.started_at < now() - timedelta(minutes=5)
                )
                .values(status="failed", error="执行中断，可手动重试", finished_at=now())
            )
            db.execute(
                update(GenerationTask)
                .where(
                    GenerationTask.status == "processing",
                    GenerationTask.started_at < now() - timedelta(seconds=1920),
                )
                .values(
                    status="failed",
                    error_code="interrupted",
                    error="生成中断，请核对日志后手动重试",
                    finished_at=now(),
                )
            )
            db.commit()
        for run_id in pending:
            dispatch_run(run_id)
        if settings.morning_supply_enabled:
            from . import morning_supply

            try:
                with worker.SessionLocal() as db:
                    morning_supply.prepare(db, now())
                    db.commit()
            except Exception:
                logger.exception("Morning supply check failed")
        reconcile()
