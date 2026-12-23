from .auxiliary_review import router as auxiliary_review_router
from .publication import router as publication_router
from .runtime_observation import router as observation_router
from .review_api import router as review_router
from .notifications import router as notification_router
from .discovery import router as discovery_router
from .topic_suggestion_api import router as topic_suggestion_router
import secrets
from datetime import timedelta

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from .operations import router as operations_router
from . import login_throttle, worker
from .generation_api import router as generation_router
from .collection_api import router as collection_router
from .digest_api import router as digest_router
from .reader import router as reader_router
from .reader_snapshot import router as reader_snapshot_router
from .auth import check_origin, hash_password, require_admin, require_member, token_hash, utc, verify_password
from .config import settings
from .content import article_data, audit, check_revision, evidence_data, latest_version, publication_checks
from .db import get_db
from .extraction import ImportFailure, canonical_url
from .models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DocumentVersion,
    Event,
    Evidence,
    ImportTask,
    LoginSession,
    Member,
    Source,
    now,
)
from .schemas import (
    ArticleCreate,
    ArticleEdit,
    EvidenceInput,
    ImportInput,
    LoginInput,
    MemberEdit,
    MemberCreate,
    PasswordChange,
    PublishInput,
    RevisionInput,
)

app = FastAPI(
    title="工业情报内容服务", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json"
)
app.include_router(auxiliary_review_router)
app.include_router(publication_router)
app.include_router(discovery_router)
app.include_router(topic_suggestion_router)
app.include_router(notification_router)
app.include_router(review_router)
app.include_router(generation_router)
app.include_router(collection_router)
app.include_router(digest_router)
app.include_router(reader_router)
app.include_router(reader_snapshot_router)
app.include_router(operations_router)
app.include_router(observation_router)
DUMMY_PASSWORD = hash_password(secrets.token_urlsafe(24))


@app.exception_handler(IntegrityError)
def integrity_error(_request, _exc):
    return JSONResponse(status_code=409, content={"detail": "记录已存在或同时被更新，请重新加载后重试"})


@app.exception_handler(StaleDataError)
def stale_error(_request, _exc):
    return JSONResponse(status_code=409, content={"detail": "记录已被其他操作更新，请重新加载"})


@app.exception_handler(ImportFailure)
def import_error(_request, exc):
    return JSONResponse(status_code=422, content={"detail": str(exc)})


def member_data(member):
    return {
        "id": member.id,
        "username": member.username,
        "display_name": member.display_name,
        "role": member.role,
        "active": member.active,
        "must_change_password": member.must_change_password,
    }


@app.get("/api/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok", "version": "0.1.0"}


@app.post("/api/auth/login")
def login(data: LoginInput, request: Request, response: Response, db: Session = Depends(get_db)):
    check_origin(request)
    client = request.client.host if request.client else ""
    if login_throttle.blocked(data.username, client):
        raise HTTPException(429, "尝试次数过多，请稍后再试")
    member = db.scalar(select(Member).where(Member.username == data.username).with_for_update())
    valid = verify_password(data.password, member.password_hash if member else DUMMY_PASSWORD)
    if not member or not valid or not member.active:
        login_throttle.record_failure(data.username, client)
        raise HTTPException(401, "账号、密码或成员状态无效")
    login_throttle.clear(data.username, client)
    token = secrets.token_urlsafe(32)
    record = LoginSession(
        member_id=member.id,
        token_hash=token_hash(token),
        csrf_token=secrets.token_urlsafe(32),
        expires_at=now() + timedelta(hours=settings.session_hours),
    )
    db.add(record)
    db.commit()
    response.set_cookie(
        "intel_session",
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        max_age=settings.session_hours * 3600,
        path="/api",
    )
    return {"member": member_data(member), "csrf_token": record.csrf_token}


@app.get("/api/auth/session")
def current_session(request: Request, member: Member = Depends(require_member)):
    return {"member": member_data(member), "csrf_token": request.state.login.csrf_token}


@app.post("/api/auth/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    _member: Member = Depends(require_member),
    db: Session = Depends(get_db),
):
    db.delete(request.state.login)
    db.commit()
    response.delete_cookie("intel_session", path="/api")


@app.post("/api/auth/password", status_code=204)
def change_password(
    data: PasswordChange,
    response: Response,
    member: Member = Depends(require_member),
    db: Session = Depends(get_db),
):
    if member.locked_until:
        if utc(member.locked_until) > now():
            raise HTTPException(429, "尝试次数过多，请稍后再试")
        # 锁定期结束后重新计数，避免再错一次就继续锁定。
        member.failed_logins, member.locked_until = 0, None
    if not verify_password(data.current_password, member.password_hash):
        member.failed_logins += 1
        if member.failed_logins >= 5:
            member.locked_until = now() + timedelta(minutes=15)
        db.commit()
        raise HTTPException(400, "当前密码不正确")
    if data.current_password == data.new_password:
        raise HTTPException(422, "新密码不能与当前密码相同")
    member.password_hash = hash_password(data.new_password)
    member.must_change_password = False
    member.failed_logins, member.locked_until = 0, None
    db.execute(delete(LoginSession).where(LoginSession.member_id == member.id))
    audit(db, member, "member.password_change", member.id)
    db.commit()
    response.delete_cookie("intel_session", path="/api")


@app.get("/api/admin/overview")
def overview(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return {
        "imports": dict(
            db.execute(select(ImportTask.status, func.count()).group_by(ImportTask.status)).all()
        ),
        "articles": dict(db.execute(select(Article.status, func.count()).group_by(Article.status)).all()),
        "documents": db.scalar(select(func.count()).select_from(DocumentVersion)),
        "evidence": db.scalar(select(func.count()).select_from(Evidence)),
        "generation": {
            "available": settings.generation_enabled,
            "provider": settings.generation_provider,
            "provider_label": {"deepseek": "DeepSeek", "internal": "内部模型"}.get(
                settings.generation_provider, "Codex"
            ),
            "model": settings.generation_model,
            "reasoning_effort": settings.generation_effort,
            "reason": (
                f"{settings.generation_model} · {settings.generation_effort} · 同时生成 1 篇，结果待审核"
                if settings.generation_enabled
                else "自动生成未启用"
            ),
        },
    }


@app.get("/api/admin/sources")
def sources(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return [
        {"id": s.id, "name": s.name, "url": s.url, "kind": s.kind, "language": s.language}
        for s in db.scalars(select(Source).order_by(Source.created_at.desc())).all()
    ]


def task_data(task):
    return {
        key: getattr(task, key)
        for key in [
            "id",
            "url",
            "status",
            "attempts",
            "version_id",
            "error",
            "created_at",
            "started_at",
            "finished_at",
        ]
    }


@app.post("/api/admin/imports", status_code=202)
def create_import(data: ImportInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    url = canonical_url(data.url)
    old = db.scalar(select(ImportTask).where(ImportTask.request_key == data.request_key))
    if old:
        if old.url != url or old.requested_by != member.id:
            raise HTTPException(409, "此请求编号已用于其他导入")
        return task_data(old)
    task = ImportTask(url=url, requested_by=member.id, request_key=data.request_key)
    db.add(task)
    db.flush()
    audit(db, member, "import.create", task.id)
    db.commit()
    if not worker.dispatch(task.id):
        task.error = "任务已保存，队列连接失败；恢复服务后可重新提交此任务"
        db.commit()
    return task_data(task)


@app.get("/api/admin/imports")
def imports(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    items = db.scalars(
        select(ImportTask).order_by(ImportTask.created_at.desc(), ImportTask.id).limit(limit).offset(offset)
    ).all()
    return {
        "items": [task_data(t) for t in items],
        "total": db.scalar(select(func.count()).select_from(ImportTask)),
    }


@app.post("/api/admin/imports/{task_id}/retry")
def retry_import(task_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    task = db.scalar(select(ImportTask).where(ImportTask.id == task_id).with_for_update())
    if not task:
        raise HTTPException(404, "导入任务不存在")
    if task.status not in {"failed", "queued"} or task.attempts >= worker.MAX_IMPORT_ATTEMPTS:
        raise HTTPException(409, "任务正在处理、已完成，或已达到五次处理上限")
    task.status, task.error, task.finished_at = "queued", None, None
    audit(db, member, "import.retry", task.id)
    db.commit()
    if not worker.dispatch(task.id):
        task.error = "队列连接失败，任务仍在等待"
        db.commit()
    return task_data(task)


@app.get("/api/admin/documents/{version_id}")
def document(version_id: str, _member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    version = db.get(DocumentVersion, version_id)
    if not version:
        raise HTTPException(404, "原文版本不存在")
    return {
        key: getattr(version, key)
        for key in [
            "id",
            "document_id",
            "title",
            "final_url",
            "published_date",
            "media_type",
            "parser_version",
            "content_hash",
            "blocks",
            "warnings",
            "created_at",
        ]
    }


@app.post("/api/admin/evidence", status_code=201)
def create_evidence(
    data: EvidenceInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    version = db.get(DocumentVersion, data.document_version_id)
    block = next((b for b in version.blocks if b["id"] == data.block_id), None) if version else None
    if not block or data.quote not in block["text"]:
        raise HTTPException(422, "证据摘录必须来自所选原文块，且与原文一致")
    evidence = Evidence(**data.model_dump(), created_by=member.id)
    db.add(evidence)
    db.flush()
    audit(db, member, "evidence.create", evidence.id)
    db.commit()
    return evidence_data(db, evidence)


@app.get("/api/admin/evidence")
def evidence_list(
    document_version_id: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = select(Evidence)
    if document_version_id:
        query = query.where(Evidence.document_version_id == document_version_id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    records = db.scalars(
        query.order_by(Evidence.created_at.desc(), Evidence.id).limit(limit).offset(offset)
    ).all()
    return {"items": [evidence_data(db, e) for e in records], "total": total}


@app.post("/api/admin/articles", status_code=201)
def create_article(
    data: ArticleCreate, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    event = db.scalar(select(Event).where(Event.event_key == data.event_key.strip()))
    if event:
        raise HTTPException(409, "此事件已有文章，请编辑原文章或为重要后续进展建立独立事件")
    content = data.content.model_dump(mode="json")
    event = Event(event_key=data.event_key.strip(), title=content["title"], category=content["category"])
    db.add(event)
    db.flush()
    article = Article(event_id=event.id, title=content["title"], category=content["category"])
    db.add(article)
    db.flush()
    version = ArticleVersion(
        article_id=article.id, number=article.revision, content=content, author_id=member.id
    )
    db.add(version)
    audit(db, member, "article.create", article.id)
    db.commit()
    return article_data(db, article, version)


def get_article(db, article_id, lock=False):
    query = select(Article).where(Article.id == article_id)
    article = db.scalar(query.with_for_update() if lock else query)
    if not article:
        raise HTTPException(404, "文章不存在")
    return article


@app.get("/api/admin/articles")
def admin_articles(
    limit: int = Query(30, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    records = db.scalars(
        select(Article).order_by(Article.updated_at.desc(), Article.id).limit(limit).offset(offset)
    ).all()
    return {
        "items": [article_data(db, a, latest_version(db, a)) for a in records],
        "total": db.scalar(select(func.count()).select_from(Article)),
    }


@app.get("/api/admin/articles/{article_id}")
def admin_article(article_id: str, _member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    article = get_article(db, article_id)
    result = article_data(db, article, latest_version(db, article))
    result["event_key"] = db.get(Event, article.event_id).event_key
    result["versions"] = [
        {"number": v.number, "created_at": v.created_at}
        for v in db.scalars(
            select(ArticleVersion)
            .where(ArticleVersion.article_id == article.id)
            .order_by(ArticleVersion.number.desc())
        )
    ]
    return result


@app.put("/api/admin/articles/{article_id}")
def edit_article(
    article_id: str, data: ArticleEdit, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    article = get_article(db, article_id, True)
    check_revision(article, data.expected_revision)
    content = data.content.model_dump(mode="json")
    article.title, article.category, article.updated_at = content["title"], content["category"], now()
    db.flush()
    version = ArticleVersion(
        article_id=article.id, number=article.revision, content=content, author_id=member.id
    )
    db.add(version)
    audit(db, member, "article.edit", article.id, {"version": version.number})
    db.commit()
    return article_data(db, article, version)


@app.get("/api/admin/articles/{article_id}/checks")
def checks(article_id: str, _member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    article = get_article(db, article_id)
    return publication_checks(db, latest_version(db, article).content)


@app.post("/api/admin/articles/{article_id}/publish")
def publish(
    article_id: str,
    data: PublishInput,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from .publication import policy
    policy(db, lock=True)
    article = get_article(db, article_id, True)
    check_revision(article, data.expected_revision)
    version = latest_version(db, article)
    result = publication_checks(db, version.content)
    if result["errors"]:
        raise HTTPException(422, {"message": "文章未通过发布检查", **result})
    if not data.evidence_reviewed:
        raise HTTPException(422, "请先核对原文事实、数字、条件与洞察边界")
    from .content import publish_version
    publish_version(db, article, version, member, now())
    db.commit()
    return article_data(db, article, version)


@app.post("/api/admin/articles/{article_id}/withdraw")
def withdraw(
    article_id: str,
    data: RevisionInput,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    article = get_article(db, article_id, True)
    check_revision(article, data.expected_revision)
    if article.status != "published":
        raise HTTPException(409, "文章当前未发布")
    article.status, article.updated_at = "withdrawn", now()
    audit(db, member, "article.withdraw", article.id)
    db.commit()
    return article_data(db, article, latest_version(db, article))


def published_query():
    return (
        select(Article, ArticleVersion)
        .join(
            ArticleVersion,
            (ArticleVersion.article_id == Article.id) & (ArticleVersion.number == Article.published_version),
        )
        .where(Article.status == "published")
    )


@app.get("/api/articles")
def published_articles(
    q: str = Query("", max_length=200),
    category: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_member),
    db: Session = Depends(get_db),
):
    query = published_query()
    if category:
        query = query.where(ArticleVersion.content["category"].as_string() == category)
    if q.strip():
        term = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(
            or_(
                ArticleVersion.content["title"].as_string().ilike(f"%{term}%", escape="\\"),
                ArticleVersion.content["publisher"].as_string().ilike(f"%{term}%", escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    records = db.execute(
        query.order_by(Article.first_published_at.desc(), Article.id).limit(limit).offset(offset)
    ).all()
    return {"items": [article_data(db, a, v) for a, v in records], "total": total}


@app.get("/api/articles/{article_id}")
def published_article(
    article_id: str, _member: Member = Depends(require_member), db: Session = Depends(get_db)
):
    result = db.execute(published_query().where(Article.id == article_id)).first()
    if not result:
        raise HTTPException(404, "文章不存在或未发布")
    return article_data(db, *result)


@app.get("/api/admin/members")
def members(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return [member_data(m) for m in db.scalars(select(Member).order_by(Member.created_at)).all()]


@app.post("/api/admin/members", status_code=201)
def create_member(
    data: MemberCreate,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    password = secrets.token_urlsafe(18)
    target = Member(
        username=data.username,
        display_name=data.display_name,
        password_hash=hash_password(password),
        role="member",
        must_change_password=True,
    )
    db.add(target)
    db.flush()
    audit(db, member, "member.create", target.id)
    db.commit()
    return {"member": member_data(target), "temporary_password": password}


@app.post("/api/admin/members/{member_id}/reset-password")
def reset_password(
    member_id: str,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(Member).where(Member.id == member_id).with_for_update())
    if not target:
        raise HTTPException(404, "成员不存在")
    if target.role != "member":
        raise HTTPException(409, "此入口仅可重置阅读成员的密码")
    password = secrets.token_urlsafe(18)
    target.password_hash = hash_password(password)
    target.must_change_password = True
    target.failed_logins, target.locked_until = 0, None
    db.execute(delete(LoginSession).where(LoginSession.member_id == target.id))
    audit(db, member, "member.password_reset", target.id)
    db.commit()
    return {"member": member_data(target), "temporary_password": password}


@app.patch("/api/admin/members/{member_id}")
def update_member(
    member_id: str, data: MemberEdit, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    target = db.scalar(select(Member).where(Member.id == member_id).with_for_update())
    if not target:
        raise HTTPException(404, "成员不存在")
    if member.id == target.id and not data.active:
        raise HTTPException(409, "不能停用当前管理员账号")
    target.active = data.active
    if not data.active:
        db.execute(delete(LoginSession).where(LoginSession.member_id == target.id))
    audit(db, member, "member.status", target.id, {"active": data.active})
    db.commit()
    return member_data(target)


@app.get("/api/admin/audit")
def audit_entries(
    limit: int = Query(30, ge=1, le=100),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return [
        {
            "action": a.action,
            "target_id": a.target_id,
            "member_id": a.member_id,
            "details": a.details,
            "created_at": a.created_at,
        }
        for a in db.scalars(select(AuditEntry).order_by(AuditEntry.created_at.desc()).limit(limit)).all()
    ]


if settings.admin_dist.is_dir():
    app.mount("/assets", StaticFiles(directory=settings.admin_dist / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    def admin_index():
        return FileResponse(settings.admin_dist / "index.html")
