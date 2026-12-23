"""Generate digests with the same serialized model execution boundary as articles."""

import fcntl
import json
import logging
from copy import deepcopy
from datetime import timedelta

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select, update

from . import digests, generation, worker
from .codex_provider import GenerationFailure
from .config import settings
from .model_account import ACCOUNT_ERRORS, in_hold
from .models import AuditEntry, DigestIssue, DigestSchedule, DigestTask, Member, now
from .workdays import is_workday

logger = logging.getLogger(__name__)
RETRYABLE_ERRORS = {
    "invalid_json",
    "incomplete_response",
    "empty_response",
    "generation_error",
    "network_error",
    "timeout",
    "rate_limit",
    "http_error",
}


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


def parse_output(raw, kind):
    try:
        return digests.DigestOutput.model_validate(raw)
    except ValidationError as exc:
        errors = exc.errors()
        for error in errors:
            path = error["loc"]
            if not (
                kind == "daily"
                and error["type"] == "extra_forbidden"
                and error.get("input") is None
                and len(path) == 5
                and path[:2] == ("content", "themes")
                and isinstance(path[2], int)
                and path[3] in ("reading", "insight")
                and path[4] == "lead_extra"
            ):
                raise
        cleaned = deepcopy(raw)
        for error in errors:
            _, _, index, section, field = error["loc"]
            del cleaned["content"]["themes"][index][section][field]
        return digests.DigestOutput.model_validate(cleaned)


def save_generated(db, issue, task, member, output, content, checks):
    version = digests.save_version(db, issue, task, content, member, generated=True)
    task.validation = {
        "errors": [],
        "warnings": checks["warnings"] + output.warnings + ["结构与引用检查已完成，事实和结论另行检查。"],
        "generation_warnings": output.warnings,
        "semantic_reviewed": False,
    }
    task.status, task.finished_at = "succeeded", now()
    digests.audit(db, member, "digest.generated", issue.id, {"version": version.number, "task_id": task.id})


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
            task = db.get(DigestTask, task_id)
            if task and task.automatic and in_hold(db, now(), task.provider):
                return  # 任务保持排队，账户恢复后由定时检查重新提交。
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
            output = parse_output(raw, task.source_snapshot["kind"])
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
                save_generated(db, issue, task, member, output, content, checks)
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


def retry_weekly(db, at):
    """自动周报因输出格式、网络或账户问题失败时重新生成。只处理最近一期，次数有上限。"""
    found = db.execute(
        select(DigestTask, DigestIssue)
        .join(DigestIssue, DigestIssue.id == DigestTask.issue_id)
        .where(DigestIssue.kind == "weekly", DigestTask.automatic.is_(True))
        .order_by(DigestIssue.window_end.desc(), DigestTask.created_at.desc())
        .limit(1)
    ).first()
    if not found or not settings.generation_enabled:
        return
    task, issue = found
    if (
        task.status != "failed"
        or task.provider != settings.generation_provider
        or issue.status != "draft"
        or issue.automatic_hold
        or at - issue.window_end > timedelta(days=7)
        or at - (task.finished_at or at) < timedelta(minutes=10)
        or digests.latest_version(db, issue)
        or not valid_owner(db, task.requested_by)
    ):
        return
    account = task.error_code in ACCOUNT_ERRORS
    if account and in_hold(db, at):
        return
    if not (account and task.attempts < 5 or task.error_code in RETRYABLE_ERRORS and task.attempts < 2):
        return
    task.status, task.error, task.error_code, task.finished_at = "queued", None, None, None


def catchup_daily(db, schedule, member, cfg):
    from .automatic_publication import enabled_policy
    from .publication import PUBLISH_END

    if not enabled_policy(db):
        return
    at = now()
    local = at.astimezone(digests.TZ)
    if not is_workday(local.date()):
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
    issue, task = digests.create_issue(
        db,
        "daily",
        cutoff,
        at,
        member,
        automatic=True,
        edition="interim",
        allow_morning_only=local.time() >= PUBLISH_END,
    )
    if task:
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
                    if kind == "weekly":
                        # 停用期间错过的周报不逐期补做，只生成最近一期。
                        due = max(due, digests.latest_cutoff(now(), kind, cfg))
                    elif not digests.eligible_day(due.astimezone(digests.TZ).date(), kind, cfg):
                        setattr(schedule, "next_" + kind, digests.next_cutoff(due, kind, cfg))
                        continue
                    count = (
                        select(func.count())
                        .select_from(DigestTask)
                        .where(
                            DigestTask.automatic.is_(True),
                            DigestTask.status != "empty",
                            DigestTask.created_at >= day_start,
                        )
                    )
                    if kind == "weekly":
                        count = count.where(DigestTask.prompt_version != digests.DAILY_CARDS_VERSION)
                    if db.scalar(count) >= settings.digest_daily_automatic_limit:
                        schedule.last_error = "今日自动汇总任务达到上限，未处理期次保留至次日"
                        continue
                    try:
                        with db.begin_nested():
                            start, end = digests.period(kind, due.astimezone(digests.TZ).date(), cfg)
                            digests.create_issue(db, kind, start, end, member, automatic=True)
                            setattr(schedule, "next_" + kind, digests.next_cutoff(due, kind, cfg))
                    except HTTPException as exc:
                        schedule.last_error = str(exc.detail)
                catchup_daily(db, schedule, member, cfg)
        retry_weekly(db, now())
        db.commit()
        pending = db.scalars(select(DigestTask.id).where(DigestTask.status == "queued")).all()
    for task_id in pending:
        dispatch(task_id)
