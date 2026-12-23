"""Member reading state and topics derived only from published article versions."""

import hashlib
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import digests
from .article_images import cached_image_path
from .reader_figures import document_ids_by_article, reader_figures, source_qr
from .auth import optional_member, require_member
from .config import PROJECT_ROOT
from .content import article_data
from .db import get_db
from .models import (
    Article,
    ArticleVersion,
    DigestSchedule,
    Member,
    ReaderArticleState,
    ReaderPreferences,
    TopicFollow,
    now,
)
from .reader_search import DIRECTIONS, alias_topic_ids, article_matches
from .schemas import StrictModel

router = APIRouter(prefix="/api/reader")
FIELDS = {
    "analytics": "工业分析软件",
    "platform": "工业数据平台",
    "timeseries": "时序分析",
    "phm": "振动与 PHM",
    "agent": "工业智能体",
    "application": "生产应用",
}
TOPIC_RULES = json.loads((PROJECT_ROOT / "configs/reader-topics.json").read_text())


class StateInput(StrictModel):
    favorite: bool | None = None
    read: Literal[True] | None = None


class FollowInput(StrictModel):
    followed: bool


class PreferencesInput(StrictModel):
    daily: bool
    major: bool
    weekly: bool


def records(db):
    return db.execute(
        select(Article, ArticleVersion)
        .join(
            ArticleVersion,
            (ArticleVersion.article_id == Article.id) & (ArticleVersion.number == Article.published_version),
        )
        .where(Article.status == "published")
        .order_by(Article.first_published_at.desc(), Article.id)
    ).all()


def published(db, article_id):
    row = db.execute(
        select(Article, ArticleVersion)
        .join(
            ArticleVersion,
            (ArticleVersion.article_id == Article.id) & (ArticleVersion.number == Article.published_version),
        )
        .where(Article.id == article_id, Article.status == "published")
    ).first()
    if not row:
        raise HTTPException(404, "文章不存在或已撤回")
    return row


def topics_for(content):
    topics = [{"id": "field:" + content["category"], "name": FIELDS[content["category"]], "facet": "field"}]
    publisher = content.get("publisher", "").strip()
    if publisher:
        topics.append(
            {
                "id": "org:" + hashlib.sha256(publisher.encode()).hexdigest()[:24],
                "name": publisher,
                "facet": "org",
            }
        )
    # Literal editorial rules use title and summary, never unpublished drafts or inferred model tags.
    text = (content["title"] + " " + " ".join(content.get("summary", {}).values())).casefold()
    for rule in TOPIC_RULES:
        if any(term.casefold() in text for term in rule["terms"]):
            topics.append({k: rule[k] for k in ("id", "name", "facet")})
    return topics


def catalog(db, member, rows=None):
    rows = records(db) if rows is None else rows
    items = {
        "field:" + key: {"id": "field:" + key, "name": name, "facet": "field", "count": 0}
        for key, name in FIELDS.items()
    }
    follows = (
        db.scalars(select(TopicFollow).where(TopicFollow.member_id == member.id)).all() if member else []
    )
    for follow in follows:
        items.setdefault(follow.topic_id, {**follow.topic, "count": 0})
    for _, version in rows:
        for topic in topics_for(version.content):
            items.setdefault(topic["id"], {**topic, "count": 0})["count"] += 1
    followed = {f.topic_id for f in follows}
    return [{**t, "followed": t["id"] in followed} for t in items.values()]


def states(db, member):
    if member is None:
        return {}
    return {
        s.article_id: s
        for s in db.scalars(select(ReaderArticleState).where(ReaderArticleState.member_id == member.id))
    }


def state_data(state):
    return {"read_at": state.read_at if state else None, "favorite": bool(state and state.favorite_at)}


def diagram_preview(content):
    for section in ("reading", "insight"):
        diagram = content.get(section, {}).get("diagram")
        if not diagram:
            continue
        nodes = {n["id"]: n["label"] for n in diagram["nodes"]}
        for edge in diagram["edges"]:
            if edge["basis"] == "reported":
                return {"from": nodes[edge["from"]], "to": nodes[edge["to"]], "label": edge["label"]}
    return None


def card(article, version, state=None):
    c = version.content
    return {
        "id": article.id,
        "version": version.number,
        "first_published_at": article.first_published_at,
        "content": {k: c[k] for k in ("title", "category", "publisher", "source_date", "summary")},
        **state_data(state),
    }


@router.get("/articles")
def articles(
    q: str = Query("", max_length=200),
    category: str | None = None,
    direction: Literal["agent", "software", "timeseries", "cases"] | None = None,
    topic_id: str | None = None,
    collection: Literal["favorites", "history"] | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    member: Member | None = Depends(optional_member),
    db: Session = Depends(get_db),
):
    if collection and member is None:
        raise HTTPException(401, "请登录后查看个人记录")
    member_states = states(db, member)
    rows = []
    term = q.strip().casefold()
    aliases = alias_topic_ids(term, TOPIC_RULES)
    for article, version in records(db):
        c, state = version.content, member_states.get(article.id)
        if category and c["category"] != category:
            continue
        if direction and c["category"] not in DIRECTIONS[direction]:
            continue
        topics = topics_for(c)
        if topic_id and topic_id not in {t["id"] for t in topics}:
            continue
        if collection == "favorites" and not (state and state.favorite_at):
            continue
        if collection == "history" and not (state and state.read_at):
            continue
        if term and not article_matches(term, c, topics, aliases):
            continue
        rows.append((article, version, state))
    if collection:
        rows.sort(
            key=lambda r: (getattr(r[2], "favorite_at" if collection == "favorites" else "read_at"), r[0].id),
            reverse=True,
        )
    page = rows[offset : offset + limit]
    doc_ids = document_ids_by_article(db, [version for _, version, _ in page])
    items = []
    for article, version, state in page:
        item = card(article, version, state)
        item["images"] = reader_figures(article.id, doc_ids[article.id])["images"][:1]
        item["diagram_preview"] = diagram_preview(version.content)
        items.append(item)
    return {"items": items, "total": len(rows)}


def next_daily(db):
    """下一期日报的时间，供小程序的订阅入口显示；日程停用时为空。"""
    schedule = db.get(DigestSchedule, "team")
    if not schedule or not schedule.enabled:
        return None
    config = digests.ScheduleConfig.model_validate(schedule.config)
    return digests.next_cutoff(now(), "daily", config)


@router.get("/overview")
def overview(member: Member | None = Depends(optional_member), db: Session = Depends(get_db)):
    rows, member_states = records(db), states(db, member)
    counts = {key: 0 for key in FIELDS}
    unread = favorites = history = 0
    for article, version in rows:
        counts[version.content["category"]] += 1
        state = member_states.get(article.id)
        unread += not bool(state and state.read_at)
        favorites += bool(state and state.favorite_at)
        history += bool(state and state.read_at)
    return {
        "total": len(rows),
        "unread": unread,
        "categories": counts,
        "favorites": favorites,
        "history": history,
        "follows": sum(t["followed"] for t in catalog(db, member, rows)),
        "next_daily_at": next_daily(db),
        "article_states": {a.id: state_data(member_states.get(a.id)) for a, _ in rows},
    }


@router.get("/articles/{article_id}")
def detail(article_id: str, member: Member | None = Depends(optional_member), db: Session = Depends(get_db)):
    result = article_data(db, *published(db, article_id))
    document_ids = list(dict.fromkeys(source["document_version_id"] for source in result["sources"]))
    result.update(reader_figures(article_id, document_ids))
    result.update(state_data(db.get(ReaderArticleState, (member.id, article_id)) if member else None))
    return result


@router.get("/articles/{article_id}/images/{version_id}/{key}")
def article_image(article_id: str, version_id: str, key: str, db: Session = Depends(get_db)):
    _, version = published(db, article_id)
    if version_id not in document_ids_by_article(db, [version])[article_id]:
        raise HTTPException(404, "配图不存在")
    path = cached_image_path(version_id, key)
    if not path:
        raise HTTPException(404, "配图不存在")
    return FileResponse(
        path, headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"}
    )


@router.get("/articles/{article_id}/figure-links/{version_id}/{key}/qr.png")
def figure_source_qr(article_id: str, version_id: str, key: str, db: Session = Depends(get_db)):
    _, version = published(db, article_id)
    if version_id not in document_ids_by_article(db, [version])[article_id]:
        raise HTTPException(404, "原图出处不存在")
    png = source_qr(article_id, version_id, key)
    if png is None:
        raise HTTPException(404, "原图出处不存在")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-cache"})


@router.put("/articles/{article_id}/state")
def update_state(
    article_id: str, data: StateInput, member: Member = Depends(require_member), db: Session = Depends(get_db)
):
    db.scalar(select(Member).where(Member.id == member.id).with_for_update())
    published(db, article_id)
    state = db.get(ReaderArticleState, (member.id, article_id))
    if not state:
        state = ReaderArticleState(member_id=member.id, article_id=article_id)
        db.add(state)
    if data.read:
        state.read_at = now()
    if data.favorite is not None:
        state.favorite_at = (state.favorite_at or now()) if data.favorite else None
    db.commit()
    return state_data(state)


@router.get("/topics")
def topics(
    facet: Literal["field", "product", "org", "tech"] | None = None,
    followed: bool = False,
    q: str = Query("", max_length=200),
    member: Member | None = Depends(optional_member),
    db: Session = Depends(get_db),
):
    if followed and member is None:
        raise HTTPException(401, "请登录后查看关注专题")
    items = [
        t
        for t in catalog(db, member)
        if (not facet or t["facet"] == facet)
        and (not followed or t["followed"])
        and (not q or q.casefold() in t["name"].casefold())
    ]
    return {"items": items, "total": len(items)}


@router.get("/topics/{topic_id}")
def topic_detail(
    topic_id: str, member: Member | None = Depends(optional_member), db: Session = Depends(get_db)
):
    topic = next((t for t in catalog(db, member) if t["id"] == topic_id), None)
    if not topic:
        raise HTTPException(404, "专题不存在或暂无已发布内容")
    return topic


@router.put("/topics/{topic_id}/follow")
def follow(
    topic_id: str, data: FollowInput, member: Member = Depends(require_member), db: Session = Depends(get_db)
):
    db.scalar(select(Member).where(Member.id == member.id).with_for_update())
    topic = topic_detail(topic_id, member, db)
    row = db.get(TopicFollow, (member.id, topic_id))
    if data.followed and not row:
        db.add(
            TopicFollow(
                member_id=member.id, topic_id=topic_id, topic={k: topic[k] for k in ("id", "name", "facet")}
            )
        )
    elif not data.followed and row:
        db.delete(row)
    db.commit()
    return {**topic, "followed": data.followed}


@router.get("/preferences")
def preferences(member: Member = Depends(require_member), db: Session = Depends(get_db)):
    prefs = db.get(ReaderPreferences, member.id)
    return {
        "daily": bool(prefs and prefs.daily),
        "major": bool(prefs and prefs.major),
        "weekly": bool(prefs and prefs.weekly),
        "channel_status": "not_connected",
    }


@router.put("/preferences")
def update_preferences(
    data: PreferencesInput, member: Member = Depends(require_member), db: Session = Depends(get_db)
):
    db.scalar(select(Member).where(Member.id == member.id).with_for_update())
    prefs = db.get(ReaderPreferences, member.id)
    if not prefs:
        prefs = ReaderPreferences(member_id=member.id)
        db.add(prefs)
    for key, value in data.model_dump().items():
        setattr(prefs, key, value)
    db.commit()
    return preferences(member, db)
