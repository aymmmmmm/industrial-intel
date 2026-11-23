"""Generate digests with the same serialized model execution boundary as articles."""

import fcntl
import json
import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update

from . import digests, generation, worker
from .codex_provider import GenerationFailure
from .config import settings
from .models import Article, AuditEntry, DigestIssue, DigestSchedule, DigestTask, Member, now

logger = logging.getLogger(__name__)


def dispatch(task_id):
    try:
        generate_digest.apply_async(args=[task_id], retry=False)
        return True
    except Exception:
        logger.warning("Digest queue unavailable; task remains queued", exc_info=True)
        return False


def valid_owner(db, member_id):
    member = db.get(Member, member_id)
    return member if member and member.active and member.role == "admin" else None


@worker.celery.task(
    name="industrial_intel.generate_digest",
    soft_time_limit=1860,
    time_limit=1890,
    acks_late=False,
    reject_on_worker_lost=False,
)
def generate_digest(task_id):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with (settings.data_dir / "generation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            generate_digest.apply_async(args=[task_id], countdown=15, retry=False)
            return
        with worker.SessionLocal() as db:
            claim = db.execute(
                update(DigestTask)
                .where(DigestTask.id == task_id, DigestTask.status == "queued")
                .values(
                    status="processing",
                    attempts=DigestTask.attempts + 1,
                    started_at=now(),
                    error=None,
                    error_code=None,
                    usage=None,
                    validation=None,
                )
            )
            db.commit()
            if claim.rowcount != 1:
                return
            task = db.get(DigestTask, task_id)
            attempt = task.attempts
        run_dir = None
        try:
            with worker.SessionLocal() as db:
                task = db.get(DigestTask, task_id)
                if not settings.generation_enabled or not valid_owner(db, task.requested_by):
                    raise GenerationFailure("disabled", "模型生成或提交管理员已停用")
                if digests.oversized(task.source_snapshot):
                    raise GenerationFailure("source_too_long", "汇总输入仍超过上限，未调用模型")
                checks = digests.source_checks(db, task.source_snapshot)
                if checks["errors"]:
                    raise GenerationFailure("source_unavailable", "；".join(checks["errors"]))
            run_dir = generation.prepare_run(task)
            raw, usage = worker.run_generation(task, run_dir)
            with worker.SessionLocal() as db:
                task = db.get(DigestTask, task_id)
                task.usage = usage
                db.commit()
            output = digests.DigestOutput.model_validate(raw)
            content = digests.validate_content(output.content.model_dump(mode="json"), task.source_snapshot)
            with worker.SessionLocal() as db:
                task = db.scalar(select(DigestTask).where(DigestTask.id == task_id).with_for_update())
                if task.status != "processing" or task.attempts != attempt:
                    return
                member = valid_owner(db, task.requested_by)
                if not member:
                    raise GenerationFailure("disabled", "提交管理员已停用，未保存汇总")
                checks = digests.source_checks(db, task.source_snapshot)
                if checks["errors"]:
                    raise GenerationFailure("source_unavailable", "；".join(checks["errors"]))
                issue = db.scalar(
                    select(DigestIssue).where(DigestIssue.id == task.issue_id).with_for_update()
                )
                version = digests.save_version(db, issue, task, content, member)
                task.validation = {
                    "errors": [],
                    "warnings": checks["warnings"]
                    + output.warnings
                    + ["结构与引用检查已完成，事实和结论另行检查。"],
                    "generation_warnings": output.warnings,
                    "semantic_reviewed": False,
                }
                task.status, task.finished_at = "succeeded", now()
                digests.audit(
                    db, member, "digest.generated", issue.id, {"version": version.number, "task_id": task.id}
                )
                db.commit()
        except Exception as exc:
            logger.exception("Digest failed: %s", task_id)
            with worker.SessionLocal() as db:
                db.execute(
                    update(DigestTask)
                    .where(
                        DigestTask.id == task_id,
                        DigestTask.status == "processing",
                        DigestTask.attempts == attempt,
                    )
                    .values(
                        status="failed",
                        error_code=exc.code if isinstance(exc, GenerationFailure) else "generation_error",
                        error=str(exc)
                        if isinstance(exc, GenerationFailure)
                        else "汇总生成、格式校验或保存失败，请检查日志；未自动重试",
                        finished_at=now(),
                    )
                )
                db.commit()
        finally:
            if run_dir:
                with worker.SessionLocal() as db:
                    task = db.get(DigestTask, task_id)
                    path = run_dir / "execution.json"
                    if task.attempts == attempt and task.usage is None and path.exists():
                        usage = json.loads(path.read_text()).get("usage")
                        if isinstance(usage, dict):
                            task.usage = usage
                            db.commit()
                    result = digests.task_data(task)
                (run_dir / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2, default=str)
                )


def catchup_daily(db, schedule, member, cfg):
    from .automatic_publication import enabled_policy

    if not enabled_policy(db):
        return
    local = now().astimezone(digests.TZ)
    if local.weekday() >= 5:
        return
    cutoff = digests.cutoff(local.date(), "daily", cfg)
    if local <= cutoff:
        return
    marker = "daily-catchup-" + str(local.date())
    if db.scalar(
        select(AuditEntry.id).where(
            AuditEntry.action == "digest.catchup_created", AuditEntry.target_id == marker
        )
    ):
        return
    article = db.scalar(
        select(Article)
        .where(Article.status == "published", Article.first_published_at >= cutoff)
        .order_by(Article.first_published_at.desc())
        .limit(1)
    )
    if not article:
        return
    used = db.scalar(
        select(func.count())
        .select_from(DigestTask)
        .where(
            DigestTask.automatic.is_(True),
            DigestTask.status != "empty",
            DigestTask.created_at >= local.replace(hour=0, minute=0, second=0, microsecond=0),
        )
    )
    if used >= settings.digest_daily_automatic_limit:
        return
    issue, task = digests.create_issue(db, "daily", cutoff, now(), member, automatic=True, edition="interim")
    digests.audit(db, member, "digest.catchup_created", marker, {"issue_id": issue.id})


@worker.celery.task(name="industrial_intel.digest_tick")
def digest_tick():
    pending = []
    with worker.SessionLocal() as db:
        db.execute(
            update(DigestTask)
            .where(DigestTask.status == "processing", DigestTask.started_at < now() - timedelta(seconds=1920))
            .values(
                status="failed",
                error_code="interrupted",
                error="生成中断，请核对日志后手动重试",
                finished_at=now(),
            )
        )
        schedule = db.scalar(select(DigestSchedule).where(DigestSchedule.id == "team").with_for_update())
        if schedule and schedule.enabled:
            member = valid_owner(db, schedule.requested_by)
            if not member:
                schedule.last_error = "日程管理员已停用，重新保存日程后可接管"
            else:
                cfg = digests.ScheduleConfig.model_validate(schedule.config)
                schedule.last_error = None
                day_start = now().astimezone(digests.TZ).replace(hour=0, minute=0, second=0, microsecond=0)
                for kind in ("daily", "weekly"):
                    due = getattr(schedule, "next_" + kind)
                    if due > now():
                        continue
                    used = db.scalar(
                        select(func.count())
                        .select_from(DigestTask)
                        .where(
                            DigestTask.automatic.is_(True),
                            DigestTask.status != "empty",
                            DigestTask.created_at >= day_start,
                        )
                    )
                    if used >= settings.digest_daily_automatic_limit:
                        schedule.last_error = "今日自动汇总任务达到上限，未处理期次保留至次日"
                        break
                    try:
                        with db.begin_nested():
                            start, end = digests.period(kind, due.astimezone(digests.TZ).date(), cfg)
                            digests.create_issue(db, kind, start, end, member, automatic=True)
                            setattr(schedule, "next_" + kind, digests.next_cutoff(due, kind, cfg))
                    except HTTPException as exc:
                        schedule.last_error = str(exc.detail)
                catchup_daily(db, schedule, member, cfg)
        db.commit()
        pending = db.scalars(select(DigestTask.id).where(DigestTask.status == "queued")).all()
    for task_id in pending:
        dispatch(task_id)
