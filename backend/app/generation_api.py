from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import generation, worker
from .auth import require_admin
from .codex_provider import GenerationFailure
from .config import settings
from .content import audit
from .db import get_db
from .models import DocumentVersion, GenerationTask, Member

router = APIRouter(prefix="/api/admin/generations")


@router.post("", status_code=202)
def create_generation(
    data: generation.GenerationInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    old = db.scalar(select(GenerationTask).where(GenerationTask.request_key == data.request_key))
    if old:
        source = old.source_snapshot
        if (
            old.requested_by != member.id
            or old.document_version_id != data.document_version_id
            or any(source[k] != getattr(data, k).strip() for k in ("category", "publisher"))
            or (source.get("coverage") != "fulltext" and source["nature"] != data.nature)
        ):
            raise HTTPException(409, "此请求编号已用于其他生成任务")
        return generation.task_data(old)
    if not settings.generation_enabled:
        raise HTTPException(503, "自动生成未启用")
    version = db.get(DocumentVersion, data.document_version_id)
    if not version:
        raise HTTPException(404, "原文版本不存在")
    old = db.scalar(select(GenerationTask).where(GenerationTask.document_version_id == version.id))
    if old:
        raise HTTPException(409, "此原文已有生成任务，请查看任务或重试失败任务")
    try:
        task = generation.create_task(db, version, data, member)
    except GenerationFailure as exc:
        raise HTTPException(409 if exc.code == "existing_article" else 422, str(exc)) from None
    db.commit()
    if not worker.dispatch_generation(task.id):
        task.error = "任务已保存，队列连接失败，可重新提交"
        db.commit()
    return generation.task_data(task)


@router.get("")
def list_generations(
    document_version_id: str | None = None,
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = select(GenerationTask)
    if document_version_id:
        query = query.where(GenerationTask.document_version_id == document_version_id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    records = db.scalars(
        query.order_by(GenerationTask.created_at.desc(), GenerationTask.id).limit(limit).offset(offset)
    )
    return {"items": [generation.task_data(t) for t in records], "total": total}


@router.get("/{task_id}")
def get_generation(task_id: str, _member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    task = db.get(GenerationTask, task_id)
    if not task:
        raise HTTPException(404, "生成任务不存在")
    return generation.task_data(task)


@router.post("/{task_id}/retry")
def retry_generation(task_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    if not settings.generation_enabled:
        raise HTTPException(503, "自动生成未启用")
    task = db.scalar(select(GenerationTask).where(GenerationTask.id == task_id).with_for_update())
    if not task:
        raise HTTPException(404, "生成任务不存在")
    if task.status not in {"failed", "queued"} or task.attempts >= 3:
        raise HTTPException(409, "任务正在生成、已完成，或已达到三次调用上限")
    task.status, task.error, task.error_code = "queued", None, None
    task.started_at, task.finished_at = None, None
    audit(db, member, "generation.retry", task.id)
    db.commit()
    if not worker.dispatch_generation(task.id):
        task.error = "队列连接失败，任务仍在等待"
        db.commit()
    return generation.task_data(task)
