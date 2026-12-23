"""Fixed-source discovery and bounded draft generation, with durable resume points."""

import hashlib
import re
import unicodedata
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from soupsieve import SelectorSyntaxError
from pydantic import Field, field_validator, model_validator
from sqlalchemy import select, update

from . import generation
from .codex_provider import GenerationFailure
from .config import settings
from .extraction import ImportFailure, canonical_url
from .model_account import reservation_hold
from .models import (
    CollectionBudget,
    CollectionContent,
    CollectionItem,
    CollectionRun,
    DocumentVersion,
    DiscoveryCandidate,
    GenerationTask,
    ImportTask,
    Member,
    now,
)
from .schemas import Category, Nature, StrictModel


MORNING_FALLBACK_LOOKBACK_DAYS = 7
MORNING_IMPORT_PREFIX = "collection-morning-import:"
BEIJING = ZoneInfo("Asia/Shanghai")


class PlanConfig(StrictModel):
    url: str = Field(max_length=2048)
    adapter: str = "html"
    link_selector: str = Field(default="", max_length=300)
    allowed_path: str = Field(default="/", max_length=300)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    category: Category
    publisher: str = Field(min_length=1, max_length=200)
    nature: Nature
    interval_minutes: int = Field(default=360, ge=30, le=10080)
    lookback_days: int = Field(default=30, ge=1, le=90)
    max_imports: int = Field(default=3, ge=1, le=10)
    max_entries: int = Field(default=100, ge=1, le=200)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value):
        return canonical_url(value)

    @model_validator(mode="after")
    def valid_adapter(self):
        if self.adapter not in {"html", "feed", "discovery"}:
            raise ValueError("采集方式仅支持 html、feed 或已核实公告")
        if self.adapter == "html":
            if not self.link_selector:
                raise ValueError("网页栏目必须指定文章链接选择器")
            try:
                BeautifulSoup("", "html.parser").select(self.link_selector)
            except SelectorSyntaxError as exc:
                raise ValueError("文章链接选择器无效") from exc
        if not self.allowed_path.startswith("/"):
            raise ValueError("文章路径必须以 / 开头")
        if any(not k.strip() for k in self.keywords):
            raise ValueError("关键词不能为空")
        return self


class PlanInput(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    config: PlanConfig
    enabled: bool = False


class PlanSwitch(StrictModel):
    enabled: bool


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def parse_date(text):
    if not text:
        return None
    match = re.search(r"(?<!\d)(20\d{2})[-/](\d{1,2})[-/](\d{1,2})(?!\d)", text)
    if match:
        try:
            return date(*map(int, match.groups()))
        except ValueError:
            return None
    try:
        return parsedate_to_datetime(text).date()
    except (ValueError, TypeError, OverflowError):
        return None


def identity(url):
    # Retain arXiv version suffixes and product version paths: revisions are not interchangeable.
    parts = urlsplit(canonical_url(url))
    if parts.hostname in {"arxiv.org", "export.arxiv.org"}:
        return digest("arxiv:" + re.sub(r"^/(abs|pdf)/", "", parts.path).removesuffix(".pdf"))
    if parts.hostname in {"doi.org", "dx.doi.org"}:
        return digest("doi:" + parts.path.lower())
    return digest(canonical_url(url))


def extract_entries(raw, config, final_url):
    """Discovery text is only a filter; generation always uses the fetched original."""
    config = PlanConfig.model_validate(config)
    base = urlsplit(final_url)
    entries = []
    if config.adapter == "feed":
        if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
            raise ImportFailure("订阅包含不支持的 XML 声明")
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            raise ImportFailure("订阅返回内容不是有效 XML") from None
        if root.tag.split("}")[-1] not in {"rss", "feed", "RDF"}:
            raise ImportFailure("订阅格式不是 RSS 或 Atom")
        for node in root.iter():
            if node.tag.split("}")[-1] not in {"item", "entry"}:
                continue
            children = {n.tag.split("}")[-1]: n for n in node}

            def txt(key):
                return "".join(children[key].itertext()).strip() if key in children else ""

            links = [n for n in node if n.tag.split("}")[-1] == "link"]
            link = next(
                (n.get("href") or n.text for n in links if n.get("rel", "alternate") == "alternate"), ""
            )
            if not link or not link.strip():
                continue
            published = txt("published") or txt("pubDate")
            if base.hostname == "rss.arxiv.org":
                # RSS dates describe announcements, including replacements of older papers.
                published = ""
                paper = re.fullmatch(r"oai:arXiv.org:(.+v\d+)", txt("guid") or txt("id"))
                if paper:
                    try:
                        link = canonical_url(urljoin(final_url, link))
                    except ValueError:
                        continue
                    parts = urlsplit(link)
                    identifier = parts.path.removeprefix("/abs/")
                    if (
                        parts.hostname == "arxiv.org"
                        and re.sub(r"v\d+$", "", paper[1]) == re.sub(r"v\d+$", "", identifier)
                    ):
                        link = "https://arxiv.org/abs/" + paper[1]
            entries.append((link, txt("title"), published, txt("summary") or txt("description")))
    else:
        soup = BeautifulSoup(raw, "html.parser")
        for a in soup.select(config.link_selector):
            if base.hostname == "arxiv.org" and base.path == "/search/":
                result = a.find_parent("li", class_="arxiv-result")
                title = result.select_one("p.title") if result else None
                abstract = result.select_one("span.abstract-full") if result else None
                if title:
                    # Search dates can refer to later revisions. Read the original date on the abstract page.
                    entries.append(
                        (
                            a.get("href", ""),
                            title.get_text(" ", strip=True),
                            "",
                            abstract.get_text(" ", strip=True) if abstract else "",
                        )
                    )
                continue
            heading = a.select_one("h1,h2,h3,h4")
            text = a.get_text(" ", strip=True)
            published = text
            if base.hostname == "www.taosdata.com":
                card = a.find_parent(class_="gb-query-loop-item")
                dates = card.select("time.published[datetime]") if card else []
                if len(dates) == 1:
                    published = dates[0].get("datetime", "")
            entries.append(
                (a.get("href", ""), heading.get_text(" ", strip=True) if heading else text, published, text)
            )
        if not entries:
            raise ImportFailure("栏目中未找到配置的文章链接，需检查页面结构")
    result, seen = [], set()
    for link, title, published, summary in entries:
        if not link or not link.strip() or not title:
            continue
        try:
            url = canonical_url(urljoin(final_url, link))
        except ValueError:
            continue
        parts = urlsplit(url)
        # Redirects and article downloads are still validated by the public-address downloader.
        same_host = parts.hostname == base.hostname or {parts.hostname, base.hostname} <= {
            "arxiv.org",
            "export.arxiv.org",
            "rss.arxiv.org",
        }
        if not same_host or not parts.path.startswith(config.allowed_path):
            continue
        key = identity(url)
        if key in seen:
            continue
        seen.add(key)
        text = re.sub(r"\s*-\s*", "-", (title + " " + summary).casefold())
        relevant = not config.keywords or any(k.casefold() in text for k in config.keywords)
        result.append(
            {
                "url": url,
                "title": title[:1000],
                "listed_date": parse_date(published),
                "identity_key": key,
                "relevant": relevant,
            }
        )
    # Scan the whole downloaded listing before limiting results. Unrelated feed
    # entries must not hide matching articles farther down the same response.
    # Stable ordering keeps the publisher's order within each group.
    result.sort(key=lambda entry: not entry["relevant"])
    return result[: config.max_entries]


def plan_data(plan):
    return {
        k: getattr(plan, k)
        for k in (
            "id",
            "name",
            "config",
            "enabled",
            "next_check_at",
            "last_success_at",
            "consecutive_failures",
        )
    }


def run_data(run):
    return {
        k: getattr(run, k)
        for k in (
            "id",
            "plan_id",
            "status",
            "discovered",
            "duplicates",
            "error",
            "created_at",
            "started_at",
            "finished_at",
            "raw_path",
        )
    }


def item_data(item):
    return {
        k: getattr(item, k)
        for k in (
            "id",
            "plan_id",
            "run_id",
            "url",
            "title",
            "listed_date",
            "status",
            "reason",
            "import_id",
            "generation_id",
            "duplicate_of",
            "updated_at",
        )
    }


def make_run(db, plan):
    active = db.scalar(
        select(CollectionRun).where(
            CollectionRun.plan_id == plan.id, CollectionRun.status.in_(["queued", "processing"])
        )
    )
    if active:
        return active
    run = CollectionRun(plan_id=plan.id, config=plan.config)
    db.add(run)
    plan.next_check_at = now() + timedelta(minutes=plan.config["interval_minutes"])
    db.flush()
    return run


def record_entries(db, run, entries):
    today = now().astimezone(ZoneInfo("Asia/Shanghai")).date()
    for entry in entries:
        old = db.scalar(select(CollectionItem).where(CollectionItem.identity_key == entry["identity_key"]))
        if old:
            run.duplicates += 1
            continue
        relevant = entry.pop("relevant")
        item = CollectionItem(plan_id=run.plan_id, run_id=run.id, config=run.config, **entry)
        if not relevant:
            item.status, item.reason = "skipped", "未匹配此栏目的采集关键词"
        elif item.listed_date and item.listed_date < today - timedelta(days=run.config["lookback_days"]):
            item.status, item.reason = "skipped", "原始发布日期早于近期采集窗口"
        elif item.listed_date and item.listed_date > today:
            item.status, item.reason = "needs_review", "列表日期晚于当前日期，需人工核对"
        db.add(item)
        run.discovered += 1
    db.flush()


def body_fingerprint(version):
    text = "\n".join(b.get("text", "") for b in version.blocks)
    return digest(re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip())


def valid_owner(db, plan):
    member = db.get(Member, plan.requested_by)
    return member if member and member.active and member.role == "admin" else None


def daily_limit(db):
    from .models import CollectionSettings

    config = db.get(CollectionSettings, "team")
    return config.daily_generation_limit if config else settings.collection_daily_generation_limit


def generation_limit(db, *, morning_fallback=False):
    return max(0, daily_limit(db) - int(morning_fallback))


def morning_fallback_hold(config, at, *, check_enabled=True):
    if not config.get("morning_fallback"):
        return None
    if config.get("morning_fallback_day") != at.astimezone(BEIJING).date().isoformat():
        return "晨间补位日期已过或未记录，需人工核对"
    if check_enabled and not settings.morning_supply_enabled:
        return "晨间补位已暂停，等待恢复或人工处理"
    return None


def effective_category(config):
    return "application" if config.get("morning_fallback") else config["category"]


def effective_lookback_days(config):
    days = config["lookback_days"]
    return min(MORNING_FALLBACK_LOOKBACK_DAYS, days) if config.get("morning_fallback") else days


def daily_generation_source_is_recent(published, day):
    from .digests import DAILY_SOURCE_MAX_AGE_DAYS

    return 0 <= (day - published).days <= DAILY_SOURCE_MAX_AGE_DAYS


def reserve_generation(db, *, morning_fallback=False, preserve_diversity_slot=False, at=None):
    limit = generation_limit(db, morning_fallback=morning_fallback or preserve_diversity_slot)
    if not limit:
        return False
    day = (at or now()).astimezone(BEIJING).date()
    if db.bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert

    db.execute(
        insert(CollectionBudget).values(day=day, reserved=0).on_conflict_do_nothing(index_elements=["day"])
    )
    # A reservation and the new task commit together; duplicate deliveries cannot exceed the limit.
    return (
        db.execute(
            update(CollectionBudget)
            .where(
                CollectionBudget.day == day,
                CollectionBudget.reserved < limit,
            )
            .values(reserved=CollectionBudget.reserved + 1)
        ).rowcount
        == 1
    )


def advance_item(db, item, plan, member, *, manual=False, event_owner=None, preserve_diversity_slot=False):
    """Advance one item transactionally; return newly queued work for post-commit dispatch."""
    imports, generations = [], []
    at = now()
    fallback = item.config.get("morning_fallback")
    hold = None if manual else morning_fallback_hold(item.config, at)
    if item.status == "discovered":
        if hold:
            item.reason, item.updated_at = hold, at
            return imports, generations
        prefix = MORNING_IMPORT_PREFIX if fallback and not manual else "collection-import:"
        task = ImportTask(url=item.url, requested_by=member.id, request_key=prefix + item.id)
        db.add(task)
        db.flush()
        item.import_id, item.status, item.reason = task.id, "importing", None
        db.execute(
            update(DiscoveryCandidate)
            .where(
                DiscoveryCandidate.status == "imported",
                DiscoveryCandidate.original_url == item.url,
                DiscoveryCandidate.import_id.is_(None),
            )
            .values(import_id=task.id)
        )
        imports.append(task.id)
    elif item.status == "importing":
        task = db.get(ImportTask, item.import_id)
        if task.status == "failed":
            item.status, item.reason = "failed", task.error
        elif task.status == "succeeded":
            item.status, item.reason = "ready", None
    if item.status in {"ready", "budget_wait"}:
        if hold:
            item.status, item.reason, item.updated_at = "ready", hold, at
            return imports, generations
        version = db.get(DocumentVersion, db.get(ImportTask, item.import_id).version_id)
        today = at.astimezone(BEIJING).date()
        # Dates from discovery are never silently substituted into the original document.
        if fallback and plan.config["url"] != item.config["url"]:
            item.status, item.reason = "needs_review", "相近主题的采集来源已变更，需重新核对"
        elif (item.config.get("adapter") == "discovery" or fallback) and (
            urlsplit(version.final_url).scheme,
            urlsplit(version.final_url).netloc,
        ) != ("https", urlsplit(item.config["url"]).netloc):
            item.status, item.reason = "needs_review", "导入原文已跳转至其他站点，需核实发布机构"
        elif not version.published_date:
            item.status, item.reason = "needs_review", "原文发布日期未知，未自动生成；可从原文导入页人工处理"
        elif version.published_date > today or (
            item.listed_date and item.listed_date != version.published_date
        ):
            item.status, item.reason = "needs_review", "列表与原文日期冲突或原文日期在未来，需人工核对"
        elif version.published_date < today - timedelta(days=effective_lookback_days(item.config)):
            item.status, item.reason = "skipped", "原文日期早于近期采集窗口"
        elif (
            not manual
            and not fallback
            and not daily_generation_source_is_recent(version.published_date, today)
        ):
            item.status, item.reason = "ready", "原文发布日期超过日报的 7 天范围，可人工选稿"
        elif not settings.generation_enabled:
            item.reason = "模型生成已暂停"
        else:
            existing = db.scalar(
                select(GenerationTask).where(GenerationTask.document_version_id == version.id)
            )
            if not existing:
                existing = db.scalar(
                    select(GenerationTask).where(GenerationTask.source_hash == version.content_hash)
                )
            fingerprint = body_fingerprint(version)
            claim = db.get(CollectionContent, fingerprint)
            if existing:
                item.generation_id, item.status = existing.id, "generating"
                item.reason = "复用已有生成任务，未重复调用模型"
            elif event_owner is not None and event_owner != item.id and not manual:
                item.status, item.duplicate_of = "duplicate", event_owner or None
                item.reason = "同一原文事件已有生成任务，修订版可在原文导入页核对"
            elif claim and claim.item_id != item.id:
                item.status, item.duplicate_of, item.reason = "duplicate", claim.item_id, "正文与已有候选一致"
            else:
                data = generation.GenerationInput(
                    document_version_id=version.id,
                    request_key="collection-generate:" + item.id,
                    category=effective_category(item.config),
                    publisher=item.config["publisher"],
                    nature=item.config["nature"],
                )
                if not manual and (reason := reservation_hold(db, at)):
                    item.status, item.reason, item.updated_at = "ready", reason, at
                    return imports, generations
                try:
                    # Validate before reserving; a failure leaves no partial task or reservation.
                    generation.source_snapshot(
                        version, data, morning_fallback=fallback, morning_fallback_automatic=not manual
                    )
                    with db.begin_nested():
                        if not manual and not reserve_generation(
                            db,
                            morning_fallback=bool(fallback),
                            preserve_diversity_slot=preserve_diversity_slot,
                            at=at,
                        ):
                            item.status, item.reason = (
                                "budget_wait",
                                "今日剩余生成名额留给普通稿，晨间补位不跨日"
                                if fallback
                                else "北京时间 04:00 前，最后一个自动生成名额优先用于其他栏目或发布机构"
                                if preserve_diversity_slot
                                else "已达到今日自动生成上限，等待下一个北京时间日期",
                            )
                        else:
                            task = generation.create_task(
                                db,
                                version,
                                data,
                                member,
                                morning_fallback=fallback,
                                morning_fallback_automatic=not manual,
                            )
                            if not claim:
                                db.add(CollectionContent(fingerprint=fingerprint, item_id=item.id))
                            item.generation_id, item.status, item.reason = task.id, "generating", None
                            generations.append(task.id)
                except GenerationFailure as exc:
                    # Existing article / oversized source need review, never repeated model calls.
                    item.status, item.reason = "needs_review", str(exc)
    if item.status == "generating":
        task = db.get(GenerationTask, item.generation_id)
        if task.status == "succeeded":
            item.status = "draft"
        elif task.status == "failed":
            item.status, item.reason = "failed", task.error
    item.updated_at = now()
    return imports, generations
