from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import collection, worker
from .auth import require_admin
from .collection_worker import dispatch_run
from .config import settings
from .content import audit
from .db import get_db
from .models import (
    AuditEntry,
    CollectionItem,
    CollectionPlan,
    CollectionRun,
    CollectionBudget,
    CollectionSettings,
    CollectionBatch,
    GenerationTask,
    ImportTask,
    Member,
    now,
)
from .schemas import StrictModel
from .codex_provider import GenerationFailure
from pydantic import Field
from zoneinfo import ZoneInfo

router = APIRouter(prefix="/api/admin/collection")


@router.get("/plans")
def list_plans(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    day = now().astimezone(ZoneInfo("Asia/Shanghai")).date().isoformat()
    latest_supply = db.scalar(
        select(AuditEntry)
        .where(AuditEntry.action == "collection.morning_supply", AuditEntry.target_id <= day)
        .order_by(AuditEntry.target_id.desc(), AuditEntry.created_at.desc(), AuditEntry.id.desc())
        .limit(1)
    )
    return {
        "enabled": settings.collection_enabled,
        "daily_generation_limit": collection.daily_limit(db),
        "model": settings.generation_model,
        "reasoning_effort": settings.generation_effort,
        "morning_supply": {
            "enabled": settings.morning_supply_enabled,
            "today": day,
            "latest": (
                {
                    "day": latest_supply.target_id,
                    "status": latest_supply.details["status"],
                    "message": latest_supply.details["message"],
                    "title": latest_supply.details.get("title"),
                    "item_id": latest_supply.details.get("item_id"),
                    "created_at": latest_supply.created_at,
                }
                if latest_supply
                else None
            ),
        },
        "items": [
            collection.plan_data(p)
            for p in db.scalars(select(CollectionPlan).order_by(CollectionPlan.created_at))
        ],
    }


@router.post("/plans", status_code=201)
def create_plan(
    data: collection.PlanInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    plan = CollectionPlan(
        name=data.name.strip(), config=data.config.model_dump(), enabled=data.enabled, requested_by=member.id
    )
    db.add(plan)
    db.flush()
    audit(db, member, "collection.create", plan.id)
    db.commit()
    return collection.plan_data(plan)


@router.put("/plans/{plan_id}")
def update_plan(
    plan_id: str,
    data: collection.PlanInput,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    plan = db.scalar(select(CollectionPlan).where(CollectionPlan.id == plan_id).with_for_update())
    if not plan:
        raise HTTPException(404, "采集配置不存在")
    plan.name, plan.config, plan.enabled = data.name.strip(), data.config.model_dump(), data.enabled
    plan.requested_by, plan.next_check_at = member.id, now()
    audit(db, member, "collection.update", plan.id)
    db.commit()
    return collection.plan_data(plan)


@router.post("/plans/{plan_id}/enabled")
def switch_plan(
    plan_id: str,
    data: collection.PlanSwitch,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    plan = db.scalar(select(CollectionPlan).where(CollectionPlan.id == plan_id).with_for_update())
    if not plan:
        raise HTTPException(404, "采集配置不存在")
    plan.enabled = data.enabled
    if data.enabled:
        plan.next_check_at, plan.requested_by = now(), member.id
    audit(db, member, "collection.enable" if data.enabled else "collection.pause", plan.id)
    db.commit()
    return collection.plan_data(plan)


@router.post("/plans/{plan_id}/check", status_code=202)
def check_plan(plan_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    plan = db.scalar(select(CollectionPlan).where(CollectionPlan.id == plan_id).with_for_update())
    if not plan:
        raise HTTPException(404, "采集配置不存在")
    if not settings.collection_enabled or not plan.enabled:
        raise HTTPException(409, "采集尚未启用或该来源已暂停")
    if not collection.valid_owner(db, plan):
        raise HTTPException(409, "此配置的管理员已停用；重新启用来源以接管")
    if plan.config.get("adapter") == "discovery":
        raise HTTPException(409, "此来源在新来源搜索命中官网原文后核对，无需单独扫描")
    run = collection.make_run(db, plan)
    audit(db, member, "collection.check", run.id)
    db.commit()
    dispatch_run(run.id)
    return collection.run_data(run)


@router.get("/runs")
def runs(
    plan_id: str | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = select(CollectionRun)
    if plan_id:
        query = query.where(CollectionRun.plan_id == plan_id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    return {
        "items": [
            collection.run_data(r)
            for r in db.scalars(query.order_by(CollectionRun.created_at.desc()).limit(limit).offset(offset))
        ],
        "total": total,
    }


@router.get("/items")
def items(
    plan_id: str | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = select(CollectionItem)
    if plan_id:
        query = query.where(CollectionItem.plan_id == plan_id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    records = []
    for item in db.scalars(query.order_by(CollectionItem.created_at.desc()).limit(limit).offset(offset)):
        record = collection.item_data(item)
        task = db.get(GenerationTask, item.generation_id) if item.generation_id else None
        imp = db.get(ImportTask, item.import_id) if item.import_id else None
        record.update(
            article_id=task.article_id if task else None, document_version_id=imp.version_id if imp else None
        )
        records.append(record)
    return {"items": records, "total": total}


@router.post("/items/{item_id}/retry")
def retry_item(item_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    item = db.scalar(select(CollectionItem).where(CollectionItem.id == item_id).with_for_update())
    if not item or item.status != "failed":
        raise HTTPException(409, "只有失败候选可重新处理")
    plan = db.get(CollectionPlan, item.plan_id)
    if not settings.collection_enabled or not plan.enabled or not collection.valid_owner(db, plan):
        raise HTTPException(409, "采集配置或提交管理员未启用")
    if item.generation_id:
        task = db.get(GenerationTask, item.generation_id)
        if task.status == "failed":
            raise HTTPException(409, "生成失败须在原文详情核对日志后手动重试，不自动重跑模型")
        item.status = "generating"
    elif item.import_id:
        task = db.get(ImportTask, item.import_id)
        if task.status == "failed":
            if task.attempts >= worker.MAX_IMPORT_ATTEMPTS:
                raise HTTPException(409, "原文已达到五次读取上限")
            task.status, task.error, task.finished_at = "queued", None, None
            if item.config.get("morning_fallback"):
                audit(db, member, "import.retry", task.id)
        item.status = "importing"
    else:
        item.status = "discovered"
    item.reason = None
    audit(db, member, "collection.retry", item.id)
    db.commit()
    return collection.item_data(item)


class LimitInput(StrictModel):
    expected_revision: int = Field(ge=0)
    daily_generation_limit: int = Field(ge=1, le=100)


class BatchInput(StrictModel):
    request_key: str = Field(min_length=8, max_length=36)
    item_ids: list[str] = Field(min_length=1, max_length=20)


def insert_once(db, model, values):
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    return (
        db.execute(insert(model).values(**values).on_conflict_do_nothing(index_elements=["id"])).rowcount == 1
    )


def limits_data(db):
    record = db.get(CollectionSettings, "team")
    day = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
    budget = db.get(CollectionBudget, day)
    return {
        "revision": record.revision if record else 0,
        "daily_generation_limit": collection.daily_limit(db),
        "day": day.isoformat(),
        "reserved": budget.reserved if budget else 0,
    }


@router.get("/settings")
def get_limits(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return limits_data(db)


@router.put("/settings")
def set_limits(data: LimitInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    created = insert_once(
        db,
        CollectionSettings,
        {"id": "team", "daily_generation_limit": data.daily_generation_limit, "revision": 1},
    )
    record = db.scalar(select(CollectionSettings).where(CollectionSettings.id == "team").with_for_update())
    if (0 if created else record.revision) != data.expected_revision:
        raise HTTPException(409, "生成上限已被其他操作修改，请刷新后重试")
    if not created:
        record.daily_generation_limit = data.daily_generation_limit
    audit(
        db, member, "collection.limit_update", "team", {"daily_generation_limit": data.daily_generation_limit}
    )
    db.commit()
    return limits_data(db)


@router.post("/batch", status_code=202)
def batch_generate(data: BatchInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    if not settings.collection_enabled or not settings.generation_enabled:
        raise HTTPException(409, "采集或模型生成已暂停")
    ids = sorted(set(data.item_ids))
    if len(ids) != len(data.item_ids):
        raise HTTPException(422, "批次不能包含重复候选")
    created = insert_once(
        db,
        CollectionBatch,
        {
            "id": data.request_key,
            "requested_by": member.id,
            "item_ids": ids,
            "result": [],
            "created_at": now(),
        },
    )
    record = db.scalar(
        select(CollectionBatch).where(CollectionBatch.id == data.request_key).with_for_update()
    )
    if not created:
        if record.item_ids != ids or record.requested_by != member.id:
            raise HTTPException(409, "批次编号已用于其他内容")
        return {"items": record.result, "reused": True}
    results, dispatch = [], set()
    for ident in ids:
        try:
            with db.begin_nested():
                item = db.scalar(select(CollectionItem).where(CollectionItem.id == ident).with_for_update())
                if not item:
                    raise GenerationFailure("missing", "候选不存在")
                plan = db.get(CollectionPlan, item.plan_id)
                if not plan.enabled or not collection.valid_owner(db, plan):
                    raise GenerationFailure("paused", "来源或原提交管理员已停用")
                if item.generation_id:
                    task = db.scalar(
                        select(GenerationTask)
                        .where(GenerationTask.id == item.generation_id)
                        .with_for_update()
                    )
                    if task.status == "failed":
                        if task.attempts >= 3:
                            raise GenerationFailure("retry_limit", "生成任务已达到三次启动上限")
                        task.status, task.error, task.error_code = "queued", None, None
                        task.started_at, task.finished_at, task.requested_by = None, None, member.id
                    if task.status == "queued":
                        audit(db, member, "generation.retry", task.id)
                        dispatch.add(task.id)
                    item.status, item.reason = ("draft" if task.status == "succeeded" else "generating"), None
                else:
                    imp = db.get(ImportTask, item.import_id) if item.import_id else None
                    if (
                        item.status not in {"ready", "budget_wait", "needs_review"}
                        or not imp
                        or imp.status != "succeeded"
                    ):
                        raise GenerationFailure("not_ready", "请先完成原文读取与选题复核")
                    # Topic-review items are not silently approved by the batch action.
                    if item.status == "needs_review" and not (item.reason or "").startswith(
                        "原文超过本批生成长度上限"
                    ):
                        raise GenerationFailure("review_required", "请先核对待复核原因")
                    item.status, item.reason = "ready", None
                    _, tasks = collection.advance_item(db, item, plan, member, manual=True)
                    for task_id in tasks:
                        audit(db, member, "generation.manual_start", task_id)
                    dispatch.update(tasks)
                item.updated_at = now()
                results.append(
                    {
                        "id": ident,
                        "status": item.status,
                        "generation_id": item.generation_id,
                        "reason": item.reason,
                    }
                )
        except GenerationFailure as exc:
            results.append({"id": ident, "status": "rejected", "reason": str(exc), "generation_id": None})
    record.result = results
    audit(
        db,
        member,
        "collection.manual_batch",
        data.request_key,
        {"items": results, "automatic_limit_bypassed": True},
    )
    db.commit()
    for task_id in dispatch:
        worker.dispatch_generation(task_id)
    return {"items": results, "reused": False}
