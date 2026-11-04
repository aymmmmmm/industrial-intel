from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import collection
from .auth import require_admin
from .collection_worker import dispatch_run
from .config import settings
from .content import audit
from .db import get_db
from .models import CollectionItem, CollectionPlan, CollectionRun, GenerationTask, ImportTask, Member, now

router = APIRouter(prefix="/api/admin/collection")


@router.get("/plans")
def list_plans(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return {
        "enabled": settings.collection_enabled,
        "daily_generation_limit": settings.collection_daily_generation_limit,
        "model": settings.generation_model,
        "reasoning_effort": settings.generation_effort,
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
            if task.attempts >= 3:
                raise HTTPException(409, "原文已达到三次读取上限")
            task.status, task.error = "queued", None
        item.status = "importing"
    else:
        item.status = "discovered"
    item.reason = None
    audit(db, member, "collection.retry", item.id)
    db.commit()
    return collection.item_data(item)
