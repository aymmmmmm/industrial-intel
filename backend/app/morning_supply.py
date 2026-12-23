"""Check the upcoming weekday digest and recover one relevant source when supply is short."""

import re
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy import or_, select

from . import automatic_publication, collection, collection_selection, digests, publication
from .auth import utc
from .codex_provider import GenerationFailure
from .config import settings
from .content import audit, publication_checks
from .models import (
    AuditEntry,
    CollectionBudget,
    CollectionItem,
    CollectionPlan,
    DigestSchedule,
    EditorialReviewTask,
    GenerationTask,
    ImportTask,
    Member,
)
from .workdays import is_workday

ACTION = "collection.morning_supply"
KEYWORD_SKIP_REASON = "未匹配此栏目的采集关键词"
LOOKBACK_DAYS = collection.MORNING_FALLBACK_LOOKBACK_DAYS
TOPICS = (
    ("软测量或过程质量预测", re.compile(r"软测量|质量预测|soft[- ]sensor|quality prediction", re.I)),
    ("故障诊断与预测性维护", re.compile(r"故障诊断|预测性维护|fault diagnosis|predictive maintenance", re.I)),
    ("生产过程监控与异常检测", re.compile(r"过程监控|异常检测|process monitoring|anomaly detection", re.I)),
    (
        "过程控制与生产优化",
        re.compile(r"过程控制|生产优化|工艺优化|process control|production optimi[sz]ation", re.I),
    ),
)
INDUSTRIAL_USE = re.compile(
    r"工业|化工|石化|产线|生产|工厂|装置|设备|机组|工艺|现场"
    r"|\bindustrial\b|\bplant\b|\bmanufacturing\b|\bproduction\b"
    r"|\brefinery\b|\bchemical\b|\bmachine\b|\bfactory\b|\bfield deployment\b",
    re.I,
)
EXCLUDED = re.compile(
    r"报名|培训|课程|招聘|获奖|荣获|获评|重磅|白皮书下载|活动预告"
    r"|\bwebinar\b|\btraining\b|\baward(?:s|ed)?\b|\bregistration\b|\bregister now\b",
    re.I,
)


def _record(day, status, message, **fields):
    return {"day": day.isoformat(), "status": status, "message": message, **fields}


def _entries(day):
    return select(AuditEntry).where(AuditEntry.action == ACTION, AuditEntry.target_id == day.isoformat())


def _window(at, schedule):
    day = at.date()
    config = digests.ScheduleConfig.model_validate(schedule.config) if schedule else digests.ScheduleConfig()
    cutoff = digests.cutoff(day, "daily", config)
    if not is_workday(day) or not cutoff - timedelta(minutes=105) <= at < cutoff - timedelta(minutes=75):
        return None
    previous = day - timedelta(days=1)
    while not digests.eligible_day(previous, "daily", config):
        previous -= timedelta(days=1)
    return digests.cutoff(previous, "daily", config), cutoff


def _fallback_candidate(db, day, at, *, lock):
    since = day - timedelta(days=LOOKBACK_DAYS)
    query = (
        select(CollectionItem, CollectionPlan)
        .join(CollectionPlan, CollectionPlan.id == CollectionItem.plan_id)
        .join(Member, Member.id == CollectionPlan.requested_by)
        .where(
            CollectionPlan.enabled.is_(True),
            Member.active.is_(True),
            Member.role == "admin",
            CollectionItem.status == "skipped",
            CollectionItem.reason == KEYWORD_SKIP_REASON,
            CollectionItem.created_at.between(at - timedelta(days=LOOKBACK_DAYS), at),
            CollectionItem.import_id.is_(None),
            CollectionItem.generation_id.is_(None),
            CollectionItem.duplicate_of.is_(None),
            CollectionItem.config["morning_fallback"].as_string().is_(None),
            CollectionPlan.config["adapter"].as_string().in_(("html", "feed")),
            CollectionPlan.config["category"].as_string().in_(("analytics", "platform", "agent")),
            or_(CollectionItem.listed_date.is_(None), CollectionItem.listed_date.between(since, day)),
        )
        .order_by(
            CollectionItem.listed_date.desc().nulls_last(),
            CollectionItem.created_at.desc(),
            CollectionItem.id,
        )
    )
    for item, plan in db.execute(query):
        if any(
            item.config.get(key) != plan.config.get(key)
            for key in ("url", "adapter", "category", "publisher")
        ):
            continue
        try:
            url, source = urlsplit(item.url), urlsplit(plan.config["url"])
        except ValueError:
            continue
        if (url.scheme, url.netloc) != ("https", source.netloc) or not url.path.startswith(
            plan.config.get("allowed_path", "/")
        ):
            continue
        if item.listed_date and item.listed_date < day - timedelta(
            days=min(LOOKBACK_DAYS, plan.config["lookback_days"])
        ):
            continue
        if EXCLUDED.search(item.title) or not INDUSTRIAL_USE.search(item.title):
            continue
        for topic, pattern in TOPICS:
            if not pattern.search(item.title):
                continue
            if lock:
                # Lock only the chosen item, then recheck it against concurrent manual admission.
                item = db.scalar(
                    select(CollectionItem)
                    .where(
                        CollectionItem.id == item.id,
                        CollectionItem.status == "skipped",
                        CollectionItem.reason == KEYWORD_SKIP_REASON,
                        CollectionItem.import_id.is_(None),
                        CollectionItem.generation_id.is_(None),
                        CollectionItem.config["morning_fallback"].as_string().is_(None),
                    )
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
                if not item:
                    break
            return item, f"相近主题，与工业场景中的{topic}相关"
    return None


def _task_progress(task, stage, message):
    return {
        "message": message,
        "stage": stage,
        "task_id": task.id,
        "task_status": task.status,
        "task_created_at": task.created_at.isoformat(),
        "task_started_at": task.started_at.isoformat() if task.started_at else None,
    }


def _processing_state(db, at, drafts):
    candidate = next(
        collection_selection.ranked_candidates(
            collection_selection.available(db, at),
            at,
            collection_selection.selection_history(db, at),
            limit=1,
        ),
        None,
    )
    if candidate:
        return {
            "message": "已有近期原文等待生成",
            "stage": "waiting_for_generation",
            "item_id": candidate.id,
        }

    recent = at - timedelta(hours=12)
    active = ("queued", "processing")
    task = db.execute(
        select(ImportTask.id, ImportTask.status, ImportTask.created_at, ImportTask.started_at)
        .join(CollectionItem, CollectionItem.import_id == ImportTask.id)
        .join(CollectionPlan, CollectionPlan.id == CollectionItem.plan_id)
        .join(Member, Member.id == CollectionPlan.requested_by)
        .where(
            CollectionPlan.enabled.is_(True),
            Member.active.is_(True),
            Member.role == "admin",
            ImportTask.status.in_(active),
            ImportTask.created_at.between(recent, at),
        )
        .order_by(ImportTask.created_at, ImportTask.id)
        .limit(1)
    ).first()
    if task:
        return _task_progress(task, "import", "已有近期原文等待导入或正在导入")
    task = db.execute(
        select(GenerationTask.id, GenerationTask.status, GenerationTask.created_at, GenerationTask.started_at)
        .join(Member, Member.id == GenerationTask.requested_by)
        .join(CollectionItem, CollectionItem.generation_id == GenerationTask.id)
        .join(CollectionPlan, CollectionPlan.id == CollectionItem.plan_id)
        .where(
            Member.active.is_(True),
            Member.role == "admin",
            GenerationTask.status.in_(active),
            GenerationTask.created_at.between(recent, at),
            CollectionPlan.enabled.is_(True),
        )
        .order_by(GenerationTask.created_at, GenerationTask.id)
        .limit(1)
    ).first()
    if task:
        return _task_progress(task, "generation", "已有近期稿件等待生成或正在生成")
    for article, version, review, _ in drafts:
        if not version or version.created_at < recent or (review and review.decision == "hold"):
            continue
        task = db.execute(
            select(
                EditorialReviewTask.id, EditorialReviewTask.status,
                EditorialReviewTask.created_at, EditorialReviewTask.started_at,
            )
            .join(Member, Member.id == EditorialReviewTask.requested_by)
            .where(
                EditorialReviewTask.article_id == article.id,
                EditorialReviewTask.version == version.number,
                EditorialReviewTask.status.in_(active),
                Member.active.is_(True),
                Member.role == "admin",
            )
        ).first()
        if task:
            return _task_progress(task, "review", "已有近期稿件等待或正在进行独立复核")
    return None


def _published_supply(db, issue, start, at, covered):
    snap = digests.select_snapshot(db, "daily", start, at, enforce_limits=False)
    for article in snap["articles"]:
        if article["event_id"] in covered or not digests.daily_source_is_recent(article, issue.window_end):
            continue
        one_article = {**snap, "articles": [article]}
        checks = digests.source_checks(db, one_article)
        if checks["errors"] or checks["warnings"]:
            continue
        body = article["content"]
        if publication_checks(db, body)["errors"]:
            continue
        try:
            automatic_publication.verify_primary_date(article)
            automatic_publication.citations(db, body)
            digests.daily_card_content(issue, one_article)
        except (GenerationFailure, ValidationError):
            continue
        return True
    return False


def _inspect(db, at, schedule, *, lock=False):
    day = at.date()
    window = _window(at, schedule)
    if not window:
        return _record(day, "outside_window", "当前不在工作日晨报补位时段"), None
    if not schedule or not schedule.enabled:
        return _record(day, "inactive", "日报日程未启用"), None
    owner = db.get(Member, schedule.requested_by)
    if not owner or not owner.active or owner.role != "admin":
        return _record(day, "inactive", "日报日程管理员已停用"), None

    promoted = db.scalar(_entries(day).where(AuditEntry.details["status"].as_string() == "promoted").limit(1))
    if promoted:
        return promoted.details, None

    start, cutoff = window
    issue = SimpleNamespace(id="", edition="scheduled", window_start=start, window_end=cutoff)
    covered = digests.published_daily_events(db, issue, as_of=at)
    if _published_supply(db, issue, start, at, covered):
        return _record(day, "ready", "本期已有可收录的已发布文章", stage="published"), None

    policy = publication.policy(db)
    if not policy or not policy.enabled:
        return _record(day, "inactive", "文章排期已暂停"), None
    if publication.published_count(db, day) >= 3:
        return _record(day, "budget", "今日文章发布名额已用完", stage="publication"), None
    drafts = publication.rows(db, day)
    if any(
        not reason
        and article.event_id not in covered
        and digests.daily_source_is_recent({"content": version.content}, cutoff)
        for article, version, _, reason in drafts
    ):
        return _record(day, "ready", "已有通过审核且可排期的稿件", stage="ready_to_publish"), None
    if not settings.collection_enabled or not settings.generation_enabled:
        return _record(day, "inactive", "采集或模型生成已暂停"), None
    if not policy.automatic_enabled or not policy.automatic_start_at:
        return _record(day, "inactive", "自动审核发布未启用"), None
    budget = db.get(CollectionBudget, day)
    reserved = budget.reserved if budget else 0
    if reserved >= collection.daily_limit(db):
        return _record(day, "budget", "今日自动生成名额已用完", stage="generation"), None
    if reserved >= collection.generation_limit(db, morning_fallback=True):
        return _record(day, "budget", "今日剩余生成名额留给普通稿", stage="generation"), None
    if waiting := _processing_state(db, at, drafts):
        return _record(day, "waiting", **waiting), None

    candidate = _fallback_candidate(db, day, at, lock=lock)
    if not candidate:
        if db.scalar(
            select(CollectionPlan.id)
            .where(
                CollectionPlan.enabled.is_(True),
                CollectionPlan.consecutive_failures > 0,
                CollectionPlan.config["adapter"].as_string().in_(("html", "feed")),
            )
            .limit(1)
        ):
            return _record(day, "source_error", "部分栏目采集失败，已有候选中未找到符合规则的相近主题"), None
        return _record(day, "no_candidate", "本期缺少可用稿件，近期栏目中也没有符合规则的相近主题"), None
    item, relevance = candidate
    return _record(day, "candidate", relevance, item_id=item.id, title=item.title), item


def inspect_supply(db, at):
    """Preview the decision against current persisted state without scheduling anything."""
    local = utc(at).astimezone(digests.TZ)
    decision, _ = _inspect(db, local, db.get(DigestSchedule, "team"))
    return decision


def prepare(db, at):
    """Record the latest decision and allow at most one fallback admission per day."""
    local = utc(at).astimezone(digests.TZ)
    schedule = db.get(DigestSchedule, "team")
    if not _window(local, schedule):
        return _record(local.date(), "outside_window", "当前不在工作日晨报补位时段")
    schedule = db.scalar(
        select(DigestSchedule)
        .where(DigestSchedule.id == "team")
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    decision, item = _inspect(db, local, schedule, lock=True)
    if not schedule or decision["status"] in {"promoted", "outside_window"}:
        return decision
    owner = db.get(Member, schedule.requested_by)
    if not owner or not owner.active or owner.role != "admin":
        return decision
    if item:
        item.config = {
            **item.config,
            "morning_fallback": decision["message"],
            "morning_fallback_day": decision["day"],
        }
        item.status, item.reason, item.updated_at = "discovered", None, at
        decision.update(status="promoted", message=f"已安排相近主题导入。{decision['message']}")
    previous = db.scalar(
        _entries(local.date()).order_by(AuditEntry.created_at.desc(), AuditEntry.id.desc()).limit(1)
    )
    if not previous or previous.details != decision:
        audit(db, owner, ACTION, decision["day"], decision)
    return decision
