"""Review source blocks, historical versions and separately generated revisions."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from .auth import require_admin
from .config import settings
from .db import get_db
from .models import Article, ArticleVersion, DocumentVersion, GenerationTask, Member, RevisionCandidate, now
from .content import (
    article_data,
    audit,
    check_revision,
    evidence_data,
    referenced_ids,
    publication_checks,
)
from .models import Evidence
from .schemas import StrictModel
from . import generation, worker
from .codex_provider import GenerationFailure

router = APIRouter(prefix="/api/admin/articles")


def locked_article(db, article_id):
    article = db.scalar(select(Article).where(Article.id == article_id).with_for_update())
    if not article:
        raise HTTPException(404, "文章不存在")
    return article


@router.get("/{article_id}/versions/{number}")
def version(
    article_id: str, number: int, _member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    article = db.get(Article, article_id)
    record = db.scalar(
        select(ArticleVersion).where(ArticleVersion.article_id == article_id, ArticleVersion.number == number)
    )
    if not article or not record:
        raise HTTPException(404, "文章版本不存在")
    return article_data(db, article, record)


def candidate_data(db, task, candidate):
    return {
        **generation.task_data(task),
        "base_revision": candidate.base_revision,
        "applied_version": candidate.applied_version,
        "content": candidate.content,
        "sources": [evidence_data(db, db.get(Evidence, key)) for key in referenced_ids(candidate.content)]
        if candidate.content
        else [],
    }


@router.get("/{article_id}/candidates")
def candidates(article_id: str, _member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.execute(
        select(GenerationTask, RevisionCandidate)
        .join(RevisionCandidate, RevisionCandidate.task_id == GenerationTask.id)
        .where(RevisionCandidate.article_id == article_id)
        .order_by(GenerationTask.created_at.desc())
        .limit(20)
    )
    return {"items": [candidate_data(db, t, c) for t, c in rows]}


class Regenerate(generation.GenerationInput):
    expected_revision: int


@router.post("/{article_id}/candidates", status_code=202)
def regenerate(
    article_id: str, data: Regenerate, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    article = locked_article(db, article_id)
    old = db.scalar(select(GenerationTask).where(GenerationTask.request_key == data.request_key))
    if old:
        candidate = db.get(RevisionCandidate, old.id)
        if (
            not candidate
            or candidate.article_id != article.id
            or old.requested_by != member.id
            or old.document_version_id != data.document_version_id
            or candidate.base_revision != data.expected_revision
        ):
            raise HTTPException(409, "请求编号已用于其他任务")
        if (
            old.source_snapshot["category"] != data.category
            or old.source_snapshot["publisher"] != data.publisher.strip()
        ):
            raise HTTPException(409, "请求编号对应的生成参数不同")
        return candidate_data(db, old, candidate)
    check_revision(article, data.expected_revision)
    if not settings.generation_enabled:
        raise HTTPException(503, "自动生成未启用")
    active = db.scalar(
        select(GenerationTask.id)
        .join(RevisionCandidate, RevisionCandidate.task_id == GenerationTask.id)
        .where(
            RevisionCandidate.article_id == article.id, GenerationTask.status.in_(["queued", "processing"])
        )
    )
    if active:
        raise HTTPException(409, "此文章已有候选稿正在生成")
    source = db.get(DocumentVersion, data.document_version_id)
    if not source:
        raise HTTPException(404, "原文版本不存在")
    try:
        task = generation.create_task(db, source, data, member, revision_article=article)
    except GenerationFailure as exc:
        raise HTTPException(422, str(exc)) from None
    db.commit()
    if not worker.dispatch_generation(task.id):
        task.error = "任务已保存，队列暂不可用，可重试"
        db.commit()
    return candidate_data(db, task, db.get(RevisionCandidate, task.id))


class Apply(StrictModel):
    expected_revision: int


@router.post("/{article_id}/candidates/{task_id}/apply")
def apply(
    article_id: str,
    task_id: str,
    data: Apply,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    article = locked_article(db, article_id)
    candidate = db.get(RevisionCandidate, task_id)
    task = db.get(GenerationTask, task_id)
    if not candidate or candidate.article_id != article.id:
        raise HTTPException(404, "候选稿不存在")
    if candidate.applied_version:
        raise HTTPException(409, "候选稿已采用，请在文章中继续编辑")
    check_revision(article, data.expected_revision)
    if candidate.base_revision != article.revision:
        raise HTTPException(409, "生成后文章已有其他修改，请先比较差异；不能直接覆盖")
    if task.status != "succeeded" or not candidate.content:
        raise HTTPException(409, "候选稿尚未生成成功")
    checks = publication_checks(db, candidate.content)
    if checks["errors"]:
        raise HTTPException(422, "；".join(checks["errors"]))
    content = candidate.content
    article.title, article.category, article.updated_at = content["title"], content["category"], now()
    db.flush()
    version = ArticleVersion(
        article_id=article.id, number=article.revision, content=content, author_id=member.id
    )
    db.add(version)
    candidate.applied_version = version.number
    audit(
        db, member, "article.candidate_applied", article.id, {"task_id": task.id, "version": version.number}
    )
    db.commit()
    return article_data(db, article, version)
