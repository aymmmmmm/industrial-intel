"""Pause automatic model work while the provider account is unusable."""

from datetime import timedelta

from sqlalchemy import select

from .config import settings
from .models import AuditEntry, DigestTask, EditorialReviewTask, GenerationTask

ACCOUNT_ERRORS = {
    "insufficient_balance",
    "authentication",
    "missing_key",
    "invalid_key",
    "key_permissions",
    "missing_internal_model",
}
HOLD = timedelta(hours=6)
MANUAL_ACTIONS = ("generation.retry", "generation.manual_start")


def account_failed_at(db, provider=None):
    """返回指定模型服务（默认为当前配置）的账户最近一次失败的时间；之后已有正常响应时返回 None。"""
    attempts = []
    for model in (GenerationTask, EditorialReviewTask, DigestTask):
        attempts += db.execute(
            select(model.finished_at, model.status, model.error_code, model.usage)
            .where(model.provider == (provider or settings.generation_provider), model.finished_at.is_not(None))
            .order_by(model.finished_at.desc())
            .limit(20)
        ).all()
    for finished_at, status, error_code, usage in sorted(attempts, key=lambda row: row[0], reverse=True):
        if status == "failed" and error_code in ACCOUNT_ERRORS:
            return finished_at
        # 其他失败若带有用量，说明模型已经响应，账户可用。
        if status == "succeeded" or usage:
            return None
    return None


def in_hold(db, at, provider=None):
    failed_at = account_failed_at(db, provider)
    return failed_at is not None and at - failed_at < HOLD


def automatic_task_waits(db, task, at):
    """暂停期间保留自动任务；管理员明确启动的任务可以立即执行。"""
    if not task.request_key.startswith(("collection-generate:", "auto-repair-")) or not in_hold(
        db, at, task.provider
    ):
        return False
    return db.scalar(
        select(AuditEntry.id)
        .where(AuditEntry.action.in_(MANUAL_ACTIONS), AuditEntry.target_id == task.id)
        .limit(1)
    ) is None


def reservation_hold(db, at):
    """返回暂不预约名额的原因。暂停期过后，每次只放行一个任务确认账户是否恢复。"""
    failed_at = account_failed_at(db)
    if failed_at is None:
        return None
    if at - failed_at < HOLD:
        return "模型账户余额不足或密钥不可用，已暂停自动生成"
    active = select(GenerationTask.id).where(GenerationTask.status.in_(["queued", "processing"])).limit(1)
    if db.scalar(active):
        return "正在用一个任务确认模型账户是否恢复"
    return None
