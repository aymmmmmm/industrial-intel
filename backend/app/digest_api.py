from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import automatic_publication, digests, digest_worker, generation
from .auth import optional_member, require_admin
from .codex_provider import GenerationFailure
from .config import settings
from .content import audit
from .db import get_db
from .reader import diagram_preview
from .reader_figures import reader_figures
from .models import Article, DigestIssue, DigestSchedule, DigestTask, EditorialReviewTask, Member, now
from .schemas import PublishInput, RevisionInput

router = APIRouter()
BASE = "/api/admin/digests"


def config(db):
    schedule = db.get(DigestSchedule, "team")
    return digests.ScheduleConfig.model_validate(schedule.config) if schedule else digests.ScheduleConfig()


def get_issue(db, issue_id, revision=None):
    query = select(DigestIssue).where(DigestIssue.id == issue_id)
    issue = db.scalar(query.with_for_update() if revision is not None else query)
    if not issue:
        raise HTTPException(404, "汇总期次不存在")
    if revision is not None and issue.revision != revision:
        raise HTTPException(409, "汇总已更新，请重新加载")
    return issue


def ensure_idle(db, issue):
    if db.scalar(
        select(DigestTask.id).where(
            DigestTask.issue_id == issue.id, DigestTask.status.in_(["queued", "processing"])
        )
    ):
        raise HTTPException(409, "此期次正在生成，请完成后再编辑或审核")


@router.get(BASE + "/schedule")
def schedule_data(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    schedule = db.get(DigestSchedule, "team")
    cfg = config(db)
    return {
        "enabled": bool(schedule and schedule.enabled),
        "config": cfg.model_dump(),
        "timezone": "Asia/Shanghai",
        "next_daily": schedule.next_daily if schedule else None,
        "next_weekly": schedule.next_weekly if schedule else None,
        "last_error": schedule.last_error if schedule else None,
        "daily_limit": settings.digest_daily_automatic_limit,
        "model": settings.generation_model,
        "reasoning_effort": settings.generation_effort,
        "latest_daily_date": digests.latest_cutoff(now(), "daily", cfg).date(),
        "latest_weekly_date": digests.latest_cutoff(now(), "weekly", cfg).date(),
    }


@router.put(BASE + "/schedule")
def update_schedule(
    data: digests.ScheduleInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    schedule = db.scalar(select(DigestSchedule).where(DigestSchedule.id == "team").with_for_update())
    if not schedule:
        schedule = DigestSchedule(id="team")
        db.add(schedule)
    # Saving a schedule starts at the next future cutoff; historical periods are created explicitly.
    schedule.config, schedule.enabled, schedule.requested_by = (
        data.config.model_dump(),
        data.enabled,
        member.id,
    )
    schedule.next_daily = digests.next_cutoff(now(), "daily", data.config)
    schedule.next_weekly = digests.next_cutoff(now(), "weekly", data.config)
    schedule.last_error = None
    audit(db, member, "digest.schedule", "team", data.model_dump())
    db.commit()
    return schedule_data(member, db)


@router.get(BASE + "/selection")
def selection(
    kind: digests.Kind,
    cutoff_date: date,
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    start, end = digests.period(kind, cutoff_date, config(db))
    return digests.select_snapshot(db, kind, start, end)


@router.post(BASE, status_code=202)
def create(data: digests.DigestInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    start, end = digests.period(data.kind, data.cutoff_date, config(db))
    issue, task = digests.create_issue(db, data.kind, start, end, member)
    db.commit()
    if task and task.status == "queued":
        digest_worker.dispatch(task.id)
    return digests.issue_data(db, issue)


@router.get(BASE)
def list_issues(
    kind: digests.Kind | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = select(DigestIssue)
    if kind:
        query = query.where(DigestIssue.kind == kind)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(
        query.order_by(DigestIssue.window_end.desc(), DigestIssue.kind).limit(limit).offset(offset)
    )
    return {"items": [digests.issue_data(db, i) for i in rows], "total": total}


@router.post(BASE + "/current", status_code=202)
def create_current(
    data: digests.CurrentDigestInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    end = data.cutoff_at
    if end > now():
        raise HTTPException(422, "截止时间不能晚于当前时间")
    start = digests.latest_cutoff(end, data.kind, config(db))
    if end <= start:
        raise HTTPException(422, "请选择定时截止点之后的时间")
    issue, task = digests.create_issue(db, data.kind, start, end, member, edition="interim")
    db.commit()
    if task and task.status == "queued":
        digest_worker.dispatch(task.id)
    return digests.issue_data(db, issue)


@router.get(BASE + "/{issue_id}")
def detail(issue_id: str, _member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return digests.issue_data(db, get_issue(db, issue_id))


@router.post(BASE + "/{issue_id}/regenerate", status_code=202)
def regenerate(
    issue_id: str, data: RevisionInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    issue = get_issue(db, issue_id, data.expected_revision)
    task = digests.new_task(db, issue, member)
    issue.automatic_hold = True
    db.commit()
    if task.status == "queued":
        digest_worker.dispatch(task.id)
    return digests.issue_data(db, issue)


@router.post(BASE + "/{issue_id}/retry", status_code=202)
def retry(
    issue_id: str, data: RevisionInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    issue = get_issue(db, issue_id, data.expected_revision)
    task = digests.latest_task(db, issue)
    if not task or task.status not in {"queued", "failed"} or task.attempts >= 3:
        raise HTTPException(409, "任务不能重试，或已达到三次启动上限")
    cards = task.prompt_version == digests.DAILY_CARDS_VERSION
    if not cards and not settings.generation_enabled:
        raise HTTPException(503, "模型生成已停用")
    task.status, task.error, task.error_code = "queued", None, None
    task.requested_by, task.started_at, task.finished_at = member.id, None, None
    issue.updated_at = now()
    audit(db, member, "digest.retry", issue.id, {"task_id": task.id})
    if cards:
        digests.assemble_daily_cards(db, issue, task, member)
    db.commit()
    if not cards:
        digest_worker.dispatch(task.id)
    return digests.issue_data(db, issue)


@router.put(BASE + "/{issue_id}")
def edit(
    issue_id: str,
    data: digests.DigestEdit,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    issue = get_issue(db, issue_id, data.expected_revision)
    ensure_idle(db, issue)
    version = digests.latest_version(db, issue)
    if not version:
        raise HTTPException(409, "尚无可编辑的汇总版本")
    task = db.get(DigestTask, version.task_id)
    try:
        content = digests.validate_content(data.content.model_dump(mode="json"), task.source_snapshot)
    except GenerationFailure as exc:
        raise HTTPException(422, str(exc)) from None
    version = digests.save_version(db, issue, task, content, member)
    issue.automatic_hold = True
    audit(db, member, "digest.edit", issue.id, {"version": version.number})
    db.commit()
    return digests.issue_data(db, issue)


@router.post(BASE + "/{issue_id}/review-retry", status_code=202)
def review_retry(
    issue_id: str, data: RevisionInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    from . import auxiliary_review

    issue = get_issue(db, issue_id, data.expected_revision)
    version = digests.latest_version(db, issue)
    reason = automatic_publication.digest_scope(db, issue, version)
    if reason or issue.first_published_at or not settings.generation_enabled:
        raise HTTPException(409, reason or "本期已发布或模型服务已停用")
    check = db.scalar(
        select(EditorialReviewTask)
        .where(EditorialReviewTask.digest_id == issue.id, EditorialReviewTask.version == version.number)
        .with_for_update()
    )
    if (
        not check
        or check.result is not None
        or not auxiliary_review.task_data(check, version.number)["can_retry"]
    ):
        raise HTTPException(409, "仅可对本版未产生审核意见的失败任务重试一次")
    requester = db.get(Member, check.requested_by)
    if not requester or not requester.active or requester.role != "admin":
        raise HTTPException(409, "原审核任务的管理员权限已停用")
    try:
        current = automatic_publication.reviewed_digest_snapshot(db, issue, version, check)
    except (GenerationFailure, ValidationError) as exc:
        raise HTTPException(409, str(exc)) from None
    if current != check.source_snapshot:
        raise HTTPException(409, "原文或汇总已变化，不能重试原审核任务")
    audit(
        db,
        member,
        "digest.review_retry",
        issue.id,
        {
            "version": version.number,
            "review_id": check.id,
            "attempts": check.attempts,
            "error_code": check.error_code,
        },
    )
    check.status, check.error, check.error_code = "queued", None, None
    check.started_at, check.finished_at = None, None
    db.commit()
    auxiliary_review.dispatch(check.id)
    return auxiliary_review.task_data(check, version.number)


@router.post(BASE + "/{issue_id}/review-corrections")
def review_corrections(
    issue_id: str,
    data: digests.ReviewCorrections,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    from .auxiliary_review import validate_result

    issue = get_issue(db, issue_id, data.expected_revision)
    old = digests.latest_version(db, issue)
    if issue.kind != "weekly" or issue.first_published_at or issue.published_version:
        raise HTTPException(409, "仅能修订尚未发布的定时周报")
    reason = automatic_publication.digest_scope(db, issue, old)
    if reason:
        raise HTTPException(409, reason)
    check = db.get(EditorialReviewTask, data.review_id)
    if not check or (check.digest_id, check.version, check.status) != (issue.id, old.number, "succeeded"):
        raise HTTPException(409, "需要本版已完成的独立审核")
    task = db.get(DigestTask, old.task_id)
    if task.source_hash != generation.prompt_hash(generation.serialize(task.source_snapshot)):
        raise HTTPException(409, "冻结来源记录已变化")
    try:
        if automatic_publication.reviewed_digest_snapshot(db, issue, old, check) != check.source_snapshot:
            raise HTTPException(409, "原文或周报已变化，请重新核对")
        findings = validate_result(check.result, check.source_snapshot)["issues"]
        body = digests.corrected_weekly_content(old.content, task.source_snapshot, findings, data.corrections)
    except (GenerationFailure, ValidationError) as exc:
        raise HTTPException(422, str(exc)) from None
    version = digests.save_version(db, issue, task, body, member)
    audit(
        db,
        member,
        "digest.review_correction",
        issue.id,
        {
            "previous_version": old.number,
            "version": version.number,
            "task_id": task.id,
            "source_hash": task.source_hash,
            "review_id": check.id,
            "review_hash": generation.prompt_hash(generation.serialize(check.result)),
            "previous_content_hash": generation.prompt_hash(generation.serialize(old.content)),
            "content_hash": generation.prompt_hash(generation.serialize(version.content)),
            "corrections": [c.model_dump() for c in data.corrections],
        },
    )
    db.commit()
    return digests.issue_data(db, issue)


@router.post(BASE + "/{issue_id}/automatic-hold")
def hold_automatic(issue_id: str, data: RevisionInput, member=Depends(require_admin), db=Depends(get_db)):
    issue = get_issue(db, issue_id, data.expected_revision)
    issue.automatic_hold = True
    audit(db, member, "digest.automatic_hold", issue.id)
    db.commit()
    return digests.issue_data(db, issue)


@router.post(BASE + "/{issue_id}/publish")
def publish(
    issue_id: str, data: PublishInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    issue = get_issue(db, issue_id, data.expected_revision)
    ensure_idle(db, issue)
    version = digests.latest_version(db, issue)
    if not version:
        raise HTTPException(409, "空期次或未完成生成的期次不能发布")
    task = db.get(DigestTask, version.task_id)
    checks = digests.source_checks(db, task.source_snapshot)
    if checks["errors"]:
        raise HTTPException(422, "；".join(checks["errors"]) + "；请重新选取来源生成")
    if not data.evidence_reviewed:
        raise HTTPException(422, "请核对主题结论、原文引用、适用条件和来源版本变化")
    if issue.status != "published" or issue.published_version != version.number:
        issue.status, issue.published_version, issue.updated_at = "published", version.number, now()
        issue.first_published_at = issue.first_published_at or now()
        audit(
            db,
            member,
            "digest.publish",
            issue.id,
            {"version": version.number, "evidence_reviewed": True, "source_warnings": checks["warnings"]},
        )
        from .notifications import enqueue

        db.flush()
        enqueue(db, issue.kind, issue.id)
        db.commit()
    return digests.issue_data(db, issue)


@router.post(BASE + "/{issue_id}/withdraw")
def withdraw(
    issue_id: str, data: RevisionInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    issue = get_issue(db, issue_id, data.expected_revision)
    if issue.status != "published":
        raise HTTPException(409, "此期次未发布")
    issue.status, issue.updated_at = "withdrawn", now()
    audit(db, member, "digest.withdraw", issue.id)
    db.commit()
    return digests.issue_data(db, issue)


@router.get("/api/digests/{issue_id}")
def member_detail(
    issue_id: str, _member: Member | None = Depends(optional_member), db: Session = Depends(get_db)
):
    result = digests.issue_data(db, get_issue(db, issue_id), public=True)
    sources = result["sources"]
    current = dict(
        db.execute(
            select(Article.id, Article.published_version).where(
                Article.status == "published", Article.id.in_([s["id"] for s in sources])
            )
        ).all()
    )
    cards = []
    for source in sources:
        card = {**source, "diagram_preview": diagram_preview(source["content"])}
        if current.get(source["id"]) == source["version"]:
            doc_ids = dict.fromkeys(e["document_version_id"] for e in source["sources"])
            card.update(reader_figures(source["id"], doc_ids))
        cards.append(card)
    result["sources"] = cards
    return result


@router.get("/api/digests")
def member_list(
    compact: bool = False,
    kind: digests.Kind | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member | None = Depends(optional_member),
    db: Session = Depends(get_db),
):
    query = select(DigestIssue).where(DigestIssue.status == "published")
    if kind:
        query = query.where(DigestIssue.kind == kind)
    visible = []
    for issue in db.scalars(query.order_by(DigestIssue.window_end.desc(), DigestIssue.kind)):
        try:
            item = digests.issue_data(db, issue, public=True)
            if compact:
                item = {
                    **{
                        k: item[k] for k in ("id", "kind", "edition", "window_start", "window_end", "version")
                    },
                    "title": item["content"]["title"],
                    "lead": item["content"]["lead"],
                    "first_published_at": item["first_published_at"],
                    "first_theme": next((t["title"] for t in item["content"]["themes"]), None),
                    "theme_count": len(item["content"]["themes"]),
                    "article_count": len({a for t in item["content"]["themes"] for a in t["article_ids"]}),
                }
            visible.append(item)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
    return {"items": visible[offset : offset + limit], "total": len(visible)}
