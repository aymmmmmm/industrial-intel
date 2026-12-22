"""Propose new research topics without changing the active searches."""

import logging
from datetime import time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .codex_provider import GenerationFailure
from .config import settings
from .db import SessionLocal
from .models import DiscoverySearch, TopicDiscoveryRun, TopicSuggestion, now
from .topic_suggestions import collect_materials, propose_topics
from .worker import celery

logger = logging.getLogger(__name__)
BEIJING = ZoneInfo("Asia/Shanghai")
FIRST_CHECK = time(9)
REVIEW_WINDOW = timedelta(days=7)
INTERRUPTED_AFTER = timedelta(minutes=5)


def begin_run(db, at):
    day = at.astimezone(BEIJING).date()
    latest = db.scalar(select(TopicDiscoveryRun).order_by(TopicDiscoveryRun.day.desc()).limit(1).with_for_update())
    if latest and latest.status == "running":
        if at - latest.window_end < INTERRUPTED_AFTER:
            return None
        latest.status = "failed"
        latest.error = "主题发现执行中断，下次检查继续处理近期资料"
        latest.finished_at = at
        db.commit()
    if latest and latest.day == day:
        return None

    window_start = at - REVIEW_WINDOW
    last_checked = db.scalar(
        select(TopicDiscoveryRun.window_end)
        .where(TopicDiscoveryRun.status == "succeeded")
        .order_by(TopicDiscoveryRun.day.desc())
        .limit(1)
    )
    if last_checked:
        window_start = max(window_start, last_checked)
    run = TopicDiscoveryRun(day=day, window_start=window_start, window_end=at)
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if db.scalar(select(TopicDiscoveryRun.id).where(TopicDiscoveryRun.day == day)):
            return None
        raise
    return run


def tracked_topics(db):
    keywords = db.scalars(select(DiscoverySearch.query).where(DiscoverySearch.enabled.is_(True))).all()
    proposed = db.execute(
        select(TopicSuggestion.title, TopicSuggestion.query)
        .order_by(TopicSuggestion.created_at.desc())
        .limit(100)
    )
    return [{"query": query} for query in keywords] + [
        {"title": title, "query": query} for title, query in proposed
    ]


def record_result(run_id, proposals, *, error=None):
    def comparable(value):
        return " ".join(value.casefold().split())

    with SessionLocal() as db:
        run = db.scalar(select(TopicDiscoveryRun).where(TopicDiscoveryRun.id == run_id).with_for_update())
        if not run or run.status != "running":
            return
        if not error and proposals:
            titles, queries = set(), set()
            for title, query in db.execute(select(TopicSuggestion.title, TopicSuggestion.query)):
                titles.add(comparable(title))
                queries.add(comparable(query))
            for query in db.scalars(select(DiscoverySearch.query).where(DiscoverySearch.enabled.is_(True))):
                queries.add(comparable(query))
            for proposal in proposals:
                title, query = comparable(proposal["title"]), comparable(proposal["query"])
                if title in titles or query in queries:
                    continue
                db.add(TopicSuggestion(run_id=run_id, **proposal))
                titles.add(title)
                queries.add(query)
        run.status = "failed" if error else "succeeded"
        run.error, run.finished_at = error, now()
        db.commit()


@celery.task(name="industrial_intel.scan_topics", acks_late=False, reject_on_worker_lost=False)
def scan_topics():
    at = now()
    if not settings.generation_enabled or at.astimezone(BEIJING).time() < FIRST_CHECK:
        return
    with SessionLocal() as db:
        run = begin_run(db, at)
        if not run:
            return
        run_id = run.id
        start, end = run.window_start, run.window_end
    try:
        with SessionLocal() as db:
            materials = collect_materials(db, start, end)
            known = tracked_topics(db) if materials else []
        proposals = propose_topics(materials, known, settings.data_dir / "topic-discovery" / run_id) if materials else []
        record_result(run_id, proposals)
    except GenerationFailure as exc:
        logger.warning("Topic discovery failed for %s: %s", run_id, exc.code)
        record_result(run_id, [], error=str(exc))
    except Exception:
        logger.exception("Topic discovery failed for %s", run_id)
        record_result(run_id, [], error="主题发现失败，请查看运行日志")


def dispatch_if_due():
    at = now()
    local = at.astimezone(BEIJING)
    if not settings.generation_enabled or local.time() < FIRST_CHECK:
        return
    with SessionLocal() as db:
        run = db.scalar(select(TopicDiscoveryRun).where(TopicDiscoveryRun.day == local.date()))
        if run and not (run.status == "running" and at - run.window_end >= INTERRUPTED_AFTER):
            return
    scan_topics.apply_async(queue="generation", expires=270)
