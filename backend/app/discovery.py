"""Public keyword search produces review candidates, never auto-published articles."""

import hashlib
import json
import re
from datetime import timedelta
from typing import Literal
from urllib.parse import urlencode, parse_qs, urlsplit
from xml.etree import ElementTree
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, field_validator
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from . import discovery_official as official
from .auth import require_admin
from .content import audit
from .db import get_db, SessionLocal
from .extraction import canonical_url, download, ImportFailure
from .models import DiscoverySearch, DiscoveryCandidate, ImportTask, Member, AuditEntry, CollectionPlan, now
from .schemas import StrictModel, Category
from .paper_source import paper_identity
from .worker import celery, dispatch

router = APIRouter(prefix="/api/admin/discovery")
EXPIRE_DAYS = 30


class SearchInput(StrictModel):
    query: str = Field(min_length=3, max_length=300)
    category: Category
    provider: Literal["gdelt", "bing", "google_news"] = "gdelt"
    enabled: bool = True

    @field_validator("query")
    @classmethod
    def meaningful(cls, value):
        if len(value.strip()) < 3:
            raise ValueError("关键词至少三个字符")
        return value.strip()


@router.get("")
def overview(
    status: Literal["pending", "imported", "dismissed"] | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = select(DiscoveryCandidate)
    if status:
        query = query.where(DiscoveryCandidate.status == status)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    candidates = list(
        db.scalars(
            query.order_by(DiscoveryCandidate.created_at.desc(), DiscoveryCandidate.id)
            .limit(limit)
            .offset(offset)
        )
    )
    notes = {}
    for entry in db.scalars(
        select(AuditEntry)
        .where(AuditEntry.action == "discovery.review", AuditEntry.target_id.in_([c.id for c in candidates]))
        .order_by(AuditEntry.created_at)
    ):
        notes[entry.target_id] = entry.details.get("note", "")
    import_statuses = dict(
        db.execute(
            select(ImportTask.id, ImportTask.status).where(
                ImportTask.id.in_([c.import_id for c in candidates if c.import_id])
            )
        ).all()
    )
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "searches": [
            {
                k: getattr(s, k)
                for k in (
                    "id",
                    "query",
                    "category",
                    "provider",
                    "enabled",
                    "status",
                    "error",
                    "checked_at",
                    "next_check_at",
                )
            }
            for s in db.scalars(select(DiscoverySearch).order_by(DiscoverySearch.created_at))
        ],
        "candidates": [
            {
                "review_note": notes.get(c.id, ""),
                "import_status": import_statuses.get(c.import_id),
                **{
                    k: getattr(c, k)
                    for k in (
                        "id",
                        "search_id",
                        "url",
                        "title",
                        "listed_date",
                        "status",
                        "original_url",
                        "import_id",
                        "created_at",
                    )
                },
            }
            for c in candidates
        ],
    }


@router.post("/searches", status_code=201)
def create(data: SearchInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    s = DiscoverySearch(**data.model_dump(), requested_by=member.id)
    db.add(s)
    db.flush()
    audit(db, member, "discovery.create", s.id)
    db.commit()
    return {"id": s.id}


@router.put("/searches/{search_id}")
def update(
    search_id: str, data: SearchInput, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    s = db.scalar(select(DiscoverySearch).where(DiscoverySearch.id == search_id).with_for_update())
    if not s:
        raise HTTPException(404, "搜索配置不存在")
    if s.status == "processing":
        raise HTTPException(409, "正在搜索，请完成后修改")
    for k, v in data.model_dump().items():
        setattr(s, k, v)
    s.requested_by, s.next_check_at = member.id, now()
    audit(db, member, "discovery.update", s.id)
    db.commit()
    return {"id": s.id}


@router.post("/searches/{search_id}/check", status_code=202)
def check(search_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    s = db.scalar(select(DiscoverySearch).where(DiscoverySearch.id == search_id).with_for_update())
    if not s or not s.enabled:
        raise HTTPException(409, "搜索配置不存在或已暂停")
    if s.status == "processing" or (s.checked_at and now() - s.checked_at < timedelta(minutes=5)):
        raise HTTPException(409, "正在搜索或刚刚执行，请至少间隔五分钟")
    s.next_check_at, s.requested_by = now(), member.id
    audit(db, member, "discovery.check", s.id)
    db.commit()
    return {"status": "queued"}


class Review(StrictModel):
    action: Literal["import", "dismiss", "defer", "admit_official"]
    publisher: str = Field(default="", max_length=150)
    official_listing: str = Field(default="", max_length=2048)
    note: str = Field(default="", max_length=1000)
    original_url: str = Field(default="", max_length=2048)


@router.post("/candidates/{candidate_id}/review")
def review(
    candidate_id: str, data: Review, member: Member = Depends(require_admin), db: Session = Depends(get_db)
):
    c = db.scalar(select(DiscoveryCandidate).where(DiscoveryCandidate.id == candidate_id).with_for_update())
    if not c:
        raise HTTPException(404, "候选来源不存在")
    if c.status != "pending":
        return {"status": c.status, "import_id": c.import_id}
    item = None
    if data.action == "admit_official":
        search = db.get(DiscoverySearch, c.search_id)
        if search.category in {"timeseries", "phm"}:
            raise HTTPException(422, "此入口用于厂商公告，论文请核对原文后导入")
        try:
            item = official.admit(
                db,
                c,
                member,
                publisher=data.publisher,
                listing=data.official_listing,
                original=data.original_url,
                category=search.category,
                reopen=True,
            )
        except ImportFailure as exc:
            raise HTTPException(422, str(exc)) from None
    elif data.action == "dismiss":
        c.status = "dismissed"
    elif data.action == "import":
        if not data.original_url.strip():
            raise HTTPException(422, "请核对并填写厂商或论文原始链接")
        try:
            url = canonical_url(data.original_url)
        except ImportFailure as exc:
            raise HTTPException(422, str(exc)) from None
        if urlsplit(url).hostname in {"news.google.com", "www.bing.com", "bing.com"}:
            raise HTTPException(422, "请填写厂商、期刊或实际报道原始地址，不能导入搜索聚合页")
        # The importer validates DNS and redirects before making any request.
        task = ImportTask(url=url, requested_by=member.id, request_key="discovery-" + c.id)
        db.add(task)
        db.flush()
        c.status, c.original_url, c.import_id = "imported", url, task.id
    audit(
        db,
        member,
        "discovery.review",
        c.id,
        {
            "action": data.action,
            "note": data.note,
            "original_url": c.original_url,
            **(
                {"item_id": item.id, "official_listing": data.official_listing, "publisher": data.publisher}
                if item
                else {}
            ),
        },
    )
    db.commit()
    if c.import_id and data.action == "import":
        dispatch(c.import_id)
    return {"status": c.status, "import_id": c.import_id}


def search_results(query, provider):
    if provider == "gdelt":
        url = "https://api.gdeltproject.org/api/v2/doc/doc?" + urlencode(
            {
                "query": query,
                "mode": "ArtList",
                "format": "json",
                "timespan": "7d",
                "maxrecords": 30,
                "sort": "datedesc",
            }
        )
        raw, _, _ = download(url, allow_json=True)
        data = json.loads(raw)
        if "articles" not in data or not isinstance(data["articles"], list):
            raise ImportFailure("搜索服务未返回文章列表")
        return [
            {"url": a["url"], "title": a["title"], "date": a.get("seendate")} for a in data["articles"][:30]
        ]
    if provider == "google_news":
        chinese = bool(re.search(r"[\u4e00-\u9fff]", query))
        url = "https://news.google.com/rss/search?" + urlencode(
            {
                "q": query + " when:7d",
                "hl": "zh-CN" if chinese else "en-US",
                "gl": "CN" if chinese else "US",
                "ceid": "CN:zh-Hans" if chinese else "US:en",
            }
        )
    else:
        url = "https://www.bing.com/news/search?" + urlencode({"q": query, "format": "rss"})
    raw, _, _ = download(url, allow_feed=True)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ImportFailure("搜索返回了不支持的 XML")
    root = ElementTree.fromstring(raw)
    if root.tag != "rss":
        raise ImportFailure("搜索未返回 RSS")
    results = []
    for item in root.findall("./channel/item")[:30]:
        url = item.findtext("link", "")
        parts = urlsplit(url)
        if parts.hostname in {"www.bing.com", "bing.com"} and parts.path == "/news/apiclick.aspx":
            url = parse_qs(parts.query).get("url", [url])[0]
        results.append({"url": url, "title": item.findtext("title", ""), "date": item.findtext("pubDate")})
    return results


def admit_known_announcements(db, search, member, hits):
    if not hits:
        return
    plans = db.scalars(
        select(CollectionPlan).where(
            CollectionPlan.enabled.is_(True),
            CollectionPlan.config["adapter"].as_string() == "discovery",
            CollectionPlan.config["category"].as_string() == search.category,
        )
    )
    for plan in plans:
        listing = plan.config["url"]
        origin = urlsplit(listing).netloc
        # An external search headline can corroborate a known publisher only when it names that publisher.
        matched = [
            c
            for c in hits
            if c.status == "pending"
            and (
                urlsplit(c.url).netloc == origin or plan.config["publisher"].casefold() in c.title.casefold()
            )
        ]
        if not matched or not official.collection.valid_owner(db, plan):
            continue
        try:
            links, raw = official.listing_links(listing)
        except (ImportFailure, OSError):
            continue
        for candidate in matched:
            original = official.original_for_hit(candidate, listing, links)
            if original:
                candidate = db.scalar(
                    select(DiscoveryCandidate)
                    .where(DiscoveryCandidate.id == candidate.id, DiscoveryCandidate.status == "pending")
                    .with_for_update(skip_locked=True)
                    .execution_options(populate_existing=True)
                )
                if not candidate:
                    continue
                try:
                    item = official.admit(
                        db,
                        candidate,
                        member,
                        publisher=plan.config["publisher"],
                        listing=listing,
                        original=original,
                        category=search.category,
                        proof=(links, raw),
                        plan=plan,
                    )
                except ImportFailure:
                    continue
                audit(
                    db,
                    member,
                    "discovery.review",
                    candidate.id,
                    {
                        "action": "admit_official",
                        "item_id": item.id,
                        "official_listing": listing,
                        "note": "搜索原文已在核实过的发布机构官网公告栏目中找到",
                    },
                )


def run(search_id):
    with SessionLocal() as db:
        s = db.scalar(select(DiscoverySearch).where(DiscoverySearch.id == search_id).with_for_update())
        if not s or not s.enabled or s.next_check_at > now() or s.status == "processing":
            return
        member = db.get(Member, s.requested_by)
        if not member.active or member.role != "admin":
            s.enabled, s.error = False, "管理员已停用，请重新启用搜索配置"
            db.commit()
            return
        s.status, s.checked_at, s.next_check_at = "processing", now(), now() + timedelta(hours=12)
        db.commit()
        query, provider = s.query, s.provider
    try:
        results = search_results(query, provider)
        with SessionLocal() as db:
            s = db.scalar(select(DiscoverySearch).where(DiscoverySearch.id == search_id).with_for_update())
            hits = []
            for result in results:
                try:
                    url = canonical_url(result["url"])
                except ImportFailure:
                    continue
                key = hashlib.sha256(paper_identity(url).encode()).hexdigest()
                if not result["title"].strip():
                    continue
                existing = db.scalar(select(DiscoveryCandidate).where(DiscoveryCandidate.identity_key == key))
                if existing:
                    if existing.search_id == s.id and existing.status == "pending":
                        hits.append(existing)
                    continue
                # Separate search jobs may discover the same URL; rollback only that candidate.
                from sqlalchemy.exc import IntegrityError

                try:
                    with db.begin_nested():
                        candidate = DiscoveryCandidate(
                            search_id=s.id,
                            identity_key=key,
                            url=url,
                            title=result["title"][:1000],
                            listed_date=str(result.get("date") or "")[:80] or None,
                        )
                        db.add(candidate)
                        db.flush()
                        hits.append(candidate)
                except IntegrityError:
                    pass
            admit_known_announcements(db, s, db.get(Member, s.requested_by), hits)
            s.status, s.error, s.failures = "succeeded", None, 0
            db.commit()
    except Exception as exc:
        with SessionLocal() as db:
            s = db.get(DiscoverySearch, search_id)
            s.status, s.error = (
                "failed",
                str(exc)[:300] if isinstance(exc, ImportFailure) else "搜索响应无法解析，候选列表未更新",
            )
            s.failures += 1
            s.next_check_at = now() + timedelta(hours=min(24, 2 ** min(s.failures, 5)))
            db.commit()


def close_expired(db, at, limit=200):
    """关闭超过 30 天仍未核实的线索。原文超过 30 天后已不能自动发布，继续保留只会淹没新线索。"""
    expired = db.execute(
        select(DiscoveryCandidate, Member)
        .join(DiscoverySearch, DiscoverySearch.id == DiscoveryCandidate.search_id)
        .join(Member, Member.id == DiscoverySearch.requested_by)
        .where(
            DiscoveryCandidate.status == "pending",
            DiscoveryCandidate.created_at < at - timedelta(days=EXPIRE_DAYS),
        )
        .limit(limit)
        .with_for_update(skip_locked=True, of=DiscoveryCandidate)
    ).all()
    for candidate, member in expired:
        candidate.status = "dismissed"
        note = f"超过 {EXPIRE_DAYS} 天未核实，系统自动关闭"
        audit(db, member, "discovery.review", candidate.id, {"action": "expire", "note": note})
    return len(expired)


@celery.task(name="industrial_intel.discovery_tick")
def tick():
    with SessionLocal() as db:
        for s in db.scalars(
            select(DiscoverySearch).where(
                DiscoverySearch.status == "processing",
                DiscoverySearch.checked_at < now() - timedelta(minutes=10),
            )
        ):
            s.status, s.error = "failed", "搜索执行中断，稍后重新检查"
        close_expired(db, now())
        db.commit()
        ids = list(
            db.scalars(
                select(DiscoverySearch.id)
                .where(DiscoverySearch.enabled.is_(True), DiscoverySearch.next_check_at <= now())
                .order_by(DiscoverySearch.next_check_at)
                .limit(1)
            )
        )
    for search_id in ids:
        run(search_id)
    from .topic_discovery import dispatch_if_due

    dispatch_if_due()
