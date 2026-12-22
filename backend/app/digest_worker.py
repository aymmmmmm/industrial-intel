"""Generate digests with the same serialized model execution boundary as articles."""

import fcntl
import json
import logging
import re
from copy import deepcopy
from datetime import timedelta

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select, update

from . import digests, generation, worker
from .codex_provider import GenerationFailure
from .config import settings
from .models import AuditEntry, DigestIssue, DigestSchedule, DigestTask, Member, now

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


def parse_output(raw, kind):
    try:
        return digests.DigestOutput.model_validate(raw), False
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
        return digests.DigestOutput.model_validate(cleaned), True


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
            output, _ = parse_output(raw, task.source_snapshot["kind"])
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


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("汇总包含重复字段")
        result[key] = value
    return result


def recover_section_boundary(directory, task):
    if task.provider != "deepseek":
        return
    call_dir = directory / "article" / "call-1"
    execution = json.loads((call_dir / "execution.json").read_text())
    if not isinstance(execution, dict) or not (
        execution.get("provider") == task.provider
        and execution.get("model") == task.model
        and execution.get("finish_reason") == "stop"
        and execution.get("http_status") == 200
        and execution.get("outcome") == "failed"
    ):
        return
    if json.loads((call_dir / "source.json").read_text()) != task.source_snapshot:
        return
    body = (call_dir / "provider-content.txt").read_text()
    if len(body) > 1_000_000:
        return
    try:
        json.loads(body)
        return
    except json.JSONDecodeError:
        pass
    boundaries = list(re.finditer(r'\](?=\s*,\s*"insight"\s*:)', body))
    if len(boundaries) != 1:
        return
    index = boundaries[0].end()
    raw = json.loads(body[:index] + "}" + body[index:], object_pairs_hook=unique_fields)
    return digests.DigestOutput.model_validate(raw)


def recover_daily_output(db, issue_id, operator):
    """Recover a legacy model result as a draft within the caller's transaction."""
    issue = db.scalar(select(DigestIssue).where(DigestIssue.id == issue_id).with_for_update())
    if not issue or issue.kind != "daily":
        raise GenerationFailure("not_daily", "未找到指定的日报期次")
    if digests.latest_version(db, issue):
        return False
    if issue.status != "draft":
        raise GenerationFailure("not_draft", "只能恢复处于草稿状态的日报")
    task = digests.latest_task(db, issue)
    if (
        not task
        or not task.automatic
        or task.provider not in {"codex", "deepseek"}
        or task.status != "failed"
        or task.attempts < 1
        or task.error_code not in {"generation_error", "invalid_json"}
    ):
        raise GenerationFailure("not_recoverable", "此期最新任务不是可恢复输出的旧自动日报任务")
    if not valid_owner(db, task.requested_by):
        raise GenerationFailure("owner_disabled", "原任务提交管理员已停用或失去权限")
    if issue.edition == "interim" and not db.scalar(
        select(AuditEntry.id)
        .where(
            AuditEntry.action == "digest.catchup_created",
            AuditEntry.target_id == "daily-catchup-" + str(issue.window_end.astimezone(digests.TZ).date()),
            AuditEntry.details["issue_id"].as_string() == issue.id,
        )
        .limit(1)
    ):
        raise GenerationFailure("not_automatic_catchup", "阶段摘要缺少自动创建记录")
    if (
        not isinstance(task.source_snapshot, dict)
        or task.source_snapshot.get("kind") != "daily"
        or generation.prompt_hash(generation.serialize(task.source_snapshot)) != task.source_hash
        or generation.prompt_hash(task.prompt) != task.prompt_hash
    ):
        raise GenerationFailure("mismatched_task", "原任务的来源快照或提示词校验失败")

    directory = settings.data_dir / "generations" / task.id / str(task.attempts)
    try:
        request = json.loads((directory / "request.json").read_text(), object_pairs_hook=unique_fields)
        expected = dict(
            task_id=task.id,
            attempt=task.attempts,
            source_hash=task.source_hash,
            prompt_hash=task.prompt_hash,
            provider=task.provider,
            model=task.model,
        )
        if not isinstance(request, dict) or any(request.get(key) != value for key, value in expected.items()):
            raise GenerationFailure("mismatched_request", "已保存的请求与原任务记录不一致")
        snapshot = json.loads((directory / "source.json").read_text(), object_pairs_hook=unique_fields)
        if snapshot != task.source_snapshot:
            raise GenerationFailure("mismatched_snapshot", "已保存的来源快照与原任务记录不一致")
        if task.error_code == "invalid_json":
            output = recover_section_boundary(directory, task)
            if output is None:
                raise GenerationFailure("invalid_output", "已保存的模型输出无法按旧格式恢复")
        else:
            raw = json.loads((directory / "response.json").read_text(), object_pairs_hook=unique_fields)
            output, repaired = parse_output(raw, "daily")
            if not repaired:
                raise GenerationFailure("invalid_output", "已保存的模型输出与旧故障格式不一致")
        content = digests.validate_content(output.content.model_dump(mode="json"), task.source_snapshot)
        checks = digests.source_checks(db, task.source_snapshot)
    except OSError:
        raise GenerationFailure("missing_output", "原任务的请求或输出文件不可读取") from None
    except (KeyError, TypeError, ValueError):
        raise GenerationFailure("invalid_output", "已保存的模型输出未通过结构校验") from None
    if checks["errors"]:
        raise GenerationFailure("source_unavailable", "；".join(checks["errors"]))
    digests.audit(
        db,
        operator,
        "digest.output_recovered",
        issue.id,
        {
            "task_id": task.id,
            "attempt": task.attempts,
            "previous_error": task.error_code,
        },
    )
    task.error_code = task.error = None
    issue.automatic_hold = True
    save_generated(db, issue, task, operator, output, content, checks)
    return True


def catchup_daily(db, schedule, member, cfg):
    from .automatic_publication import enabled_policy
    from .publication import PUBLISH_END

    if not enabled_policy(db):
        return
    at = now()
    local = at.astimezone(digests.TZ)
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
        db.commit()
        pending = db.scalars(select(DigestTask.id).where(DigestTask.status == "queued")).all()
    for task_id in pending:
        dispatch(task_id)
