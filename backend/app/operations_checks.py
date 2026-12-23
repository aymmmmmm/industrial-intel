"""供独立监控使用的内容检查：日报是否断更、周报是否积压、模型账户和原文变化。"""

from datetime import timedelta

from sqlalchemy import select

from .config import settings
from .digests import TZ
from .model_account import account_failed_at
from .models import DigestIssue, DigestSchedule
from .source_updates import changed_articles
from .workdays import calendar_missing


def _check(key, label, status, detail):
    return {"key": key, "label": label, "status": status, "detail": detail}


def supply_check(db):
    """统计最近连续多少期定时日报没有发布内容。"""
    issues = db.scalars(
        select(DigestIssue)
        .where(DigestIssue.kind == "daily", DigestIssue.edition == "scheduled")
        .order_by(DigestIssue.window_end.desc())
        .limit(60)
    ).all()
    missed = 0
    for issue in issues:
        if issue.status == "published":
            break
        missed += 1
    last = issues[missed].window_end.astimezone(TZ) if missed < len(issues) else None
    status = "critical" if missed >= 3 else "warning" if missed else "ok"
    detail = f"最近连续 {missed} 期日报没有内容" if missed else "最近一期日报已发布"
    if last:
        detail += f"；最近发布的是 {last:%m-%d} 日报"
    return _check("content_supply", "日报内容", status, detail)


def weekly_check(db, at):
    schedule = db.get(DigestSchedule, "team")
    overdue = schedule and schedule.enabled and at - schedule.next_weekly > timedelta(hours=2)
    latest = db.scalar(
        select(DigestIssue)
        .where(DigestIssue.kind == "weekly", DigestIssue.edition == "scheduled")
        .order_by(DigestIssue.window_end.desc())
        .limit(1)
    )
    if overdue:
        due = schedule.next_weekly.astimezone(TZ)
        return _check("weekly_supply", "周报内容", "critical", f"{due:%m-%d} 的周报到期后没有生成")
    if latest and latest.status == "draft" and at - latest.window_end > timedelta(hours=2):
        end = latest.window_end.astimezone(TZ)
        return _check("weekly_supply", "周报内容", "warning", f"{end:%m-%d} 的周报仍是草稿")
    return _check("weekly_supply", "周报内容", "ok", "最近一期周报没有积压")


def model_check(db):
    if not settings.generation_enabled:
        return _check("model_account", "模型服务", "warning", "模型生成已关闭，不会产生新文章和周报")
    if failed_at := account_failed_at(db):
        detail = f"{failed_at.astimezone(TZ):%m-%d %H:%M} 账户余额不足或密钥不可用，自动生成已暂停"
        return _check("model_account", "模型服务", "critical", detail)
    return _check("model_account", "模型服务", "ok", f"使用 {settings.generation_model}")


def source_check(db, at):
    changed = changed_articles(db, at)
    if not changed:
        return _check("source_updates", "原文变化", "ok", "已核对的原文没有影响引用的变化")
    titles = "、".join(item["title"][:30] for item in changed[:3])
    detail = f"{len(changed)} 篇已发布文章的原文有变化，需要核对：{titles}"
    return _check("source_updates", "原文变化", "warning", detail)


def calendar_check(at):
    year = calendar_missing(at.astimezone(TZ).date())
    if year:
        return _check("workday_calendar", "放假安排", "warning", f"尚未录入 {year} 年放假安排，将按周一至周五处理")
    return _check("workday_calendar", "放假安排", "ok", "已录入近期放假安排")


def content_checks(db, at):
    return [supply_check(db), weekly_check(db, at), model_check(db), source_check(db, at), calendar_check(at)]
