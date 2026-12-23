"""Select imported originals before reserving the daily generation allowance."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import cached_property
import re
from zoneinfo import ZoneInfo

from sqlalchemy import select

from . import collection
from .models import (
    Article,
    CollectionItem,
    CollectionPlan,
    DocumentVersion,
    GenerationTask,
    ImportTask,
    Member,
)
from .schemas import ArticleCreate

BEIJING = ZoneInfo("Asia/Shanghai")
DIVERSITY_SLOT_RELEASE = time(4)
READY_STATES = ("importing", "ready", "budget_wait", "failed")
SPECIALIZED_APPLICATION = re.compile(
    r"\b(icu|clinical|patient|epilepsy|ecg|stock market|financial market|court cases|"
    r"traffic kriging|quantum|cryptocurrency|medical imaging)\b|临床|股价|交通流预测",
    re.I,
)
TRAINING = re.compile(r"\b(certificate|academy|webinar|register now)\b|报名|认证培训", re.I)
METHOD = re.compile(
    r"time[- ]series|forecast|temporal|change[- ]point|anomal|tsfms?|"
    r"sensor|telemetry|industrial|manufactur|vibration|fault|时序|时间序列|异常检测|振动|故障",
    re.I,
)


def release_key(title, listed, publisher, published):
    if not listed or not published or not publisher:
        return None
    headline = " ".join(title.casefold().split())
    # An identical dated, named release in both listings and both originals can have translated URL paths.
    if (
        len(headline) < 24
        or headline != " ".join(listed.casefold().split())
        or not re.search(
            r"发布|推出|\b(releases?|launch(?:es)?|introduc(?:es|ing)|announces?|unveils?)\b|\d+\.\d+",
            headline,
        )
    ):
        return None
    return (publisher.casefold(), published, headline)


@dataclass(frozen=True)
class Candidate:
    id: str
    title: str
    url: str
    published: date
    created: datetime
    category: str
    publisher: str
    lookback: int
    listed_title: str = ""
    morning_fallback: bool = False

    @cached_property
    def event(self):
        return ArticleCreate.event_identifier(self.url)

    @cached_property
    def event_keys(self):
        alias = release_key(self.title, self.listed_title, self.publisher, self.published)
        return (self.event, alias) if alias and self.category not in {"timeseries", "phm"} else (self.event,)

    @cached_property
    def relevance(self):
        if self.morning_fallback or TRAINING.search(self.title):
            return "adjacent"
        if self.category == "timeseries" and (
            SPECIALIZED_APPLICATION.search(self.title) or not METHOD.search(self.title)
        ):
            return "adjacent"
        return "direct"


@dataclass
class History:
    by_category: Counter = field(default_factory=Counter)
    by_publisher: Counter = field(default_factory=Counter)
    publications: Counter = field(default_factory=Counter)
    event_owners: dict = field(default_factory=dict)


def selection_history(db, at):
    history = History()
    day_start = datetime.combine(at.astimezone(BEIJING).date(), time.min, BEIJING)
    history.publications.update(
        db.scalars(
            select(Article.category).where(
                Article.first_published_at >= day_start - timedelta(days=7), Article.first_published_at < at
            )
        )
    )
    # The reservation key identifies the originating candidate even when other items reuse its task.
    for created, status, key, url, config, title, listed, published in db.execute(
        select(
            GenerationTask.created_at,
            GenerationTask.status,
            GenerationTask.request_key,
            DocumentVersion.final_url,
            CollectionItem.config,
            DocumentVersion.title,
            CollectionItem.title,
            DocumentVersion.published_date,
        )
        .join(DocumentVersion, DocumentVersion.id == GenerationTask.document_version_id)
        .outerjoin(CollectionItem, GenerationTask.request_key == "collection-generate:" + CollectionItem.id)
        .where(GenerationTask.created_at < at)
    ):
        # Manual tasks also protect a paper event while its first draft is still in flight.
        event = ArticleCreate.event_identifier(url)
        # 失败任务没有产生文章，不能阻止同一事件的新版本参选。
        owns_event = status != "failed"
        if not config:
            if owns_event:
                history.event_owners.setdefault(event, "")
            continue
        category = collection.effective_category(config)
        publisher = config["publisher"]
        if owns_event:
            history.event_owners[event] = key.removeprefix("collection-generate:")
            alias = release_key(title, listed, publisher, published)
            if alias and category not in {"timeseries", "phm"}:
                history.event_owners[alias] = history.event_owners[event]
        if created >= day_start:
            history.by_category[category] += 1
            history.by_publisher[publisher] += 1
    return history


def available(db, at, *, historical=False):
    today = at.astimezone(BEIJING).date()
    query = (
        select(
            CollectionItem.id,
            CollectionItem.config,
            CollectionItem.listed_date,
            CollectionItem.title,
            CollectionItem.created_at,
            DocumentVersion.title,
            DocumentVersion.final_url,
            DocumentVersion.published_date,
        )
        .join(CollectionPlan, CollectionPlan.id == CollectionItem.plan_id)
        .join(Member, Member.id == CollectionPlan.requested_by)
        .join(ImportTask, ImportTask.id == CollectionItem.import_id)
        .join(DocumentVersion, DocumentVersion.id == ImportTask.version_id)
        .where(
            CollectionPlan.enabled.is_(True),
            Member.active.is_(True),
            Member.role == "admin",
            ImportTask.status == "succeeded",
            DocumentVersion.published_date <= today,
            DocumentVersion.published_date >= today - timedelta(days=90),
        )
    )
    if historical:
        query = query.where(
            ImportTask.finished_at <= at, DocumentVersion.created_at <= at, CollectionItem.created_at <= at
        )
    else:
        query = query.where(CollectionItem.status.in_(READY_STATES), CollectionItem.generation_id.is_(None))
    result = []
    for id_, config, listed, listed_title, created, title, url, published in db.execute(query):
        if collection.morning_fallback_hold(config, at, check_enabled=not historical):
            continue
        lookback = collection.effective_lookback_days(config)
        if (
            (listed and listed != published)
            or published < today - timedelta(days=lookback)
            or not collection.daily_generation_source_is_recent(published, today)
        ):
            continue
        result.append(
            Candidate(
                id_,
                title,
                url,
                published,
                created,
                collection.effective_category(config),
                config["publisher"],
                lookback,
                listed_title,
                bool(config.get("morning_fallback")),
            )
        )
    return result


def priority(candidate, categories, publishers, recent):
    return (
        candidate.relevance != "direct",
        categories[candidate.category],
        publishers[candidate.publisher],
        recent[candidate.category] > 0,
        -candidate.published.toordinal(),
        candidate.created,
        candidate.id,
    )


def preserve_diversity_slot(candidate, at, history, daily_limit):
    if not candidate or daily_limit <= 1 or at.astimezone(BEIJING).time() >= DIVERSITY_SLOT_RELEASE:
        return False
    if not history.by_category or (len(history.by_category) > 1 and len(history.by_publisher) > 1):
        return False
    return candidate.relevance != "direct" or (
        candidate.category in history.by_category and candidate.publisher in history.by_publisher
    )


def ranked_candidates(candidates, at, history, *, limit=None):
    """Recompute the next pick after each event. Empty topics never reserve a slot."""
    pending = [c for c in candidates if not any(k in history.event_owners for k in c.event_keys)]
    categories, publishers = history.by_category.copy(), history.by_publisher.copy()
    day = at.astimezone(BEIJING).date()
    pending = [c for c in pending if collection.daily_generation_source_is_recent(c.published, day)]
    while pending and (limit is None or limit > 0):
        pick = min(pending, key=lambda c: priority(c, categories, publishers, history.publications))
        yield pick
        used = set(pick.event_keys)
        pending = [c for c in pending if used.isdisjoint(c.event_keys)]
        categories[pick.category] += 1
        publishers[pick.publisher] += 1
        if limit is not None:
            limit -= 1
