from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .auth import require_admin
from .content import audit
from .db import get_db
from .discovery import SearchInput
from .models import DiscoverySearch, Member, TopicDiscoveryRun, TopicSuggestion, now
from .schemas import StrictModel

router = APIRouter(prefix="/api/admin/topic-suggestions")


class ConfirmInput(StrictModel):
    query: str


@router.get("")
def overview(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    latest = db.scalar(
        select(TopicDiscoveryRun).order_by(TopicDiscoveryRun.created_at.desc(), TopicDiscoveryRun.id).limit(1)
    )
    suggestions = db.scalars(
        select(TopicSuggestion).order_by(TopicSuggestion.created_at.desc(), TopicSuggestion.id)
    )
    return {
        "suggestions": [
            {
                "id": item.id,
                "title": item.title,
                "reason": item.reason,
                "query": item.query,
                "category": item.category,
                "evidence": item.evidence,
                "status": item.status,
                "search_id": item.search_id,
                "created_at": item.created_at,
                "reviewed_at": item.reviewed_at,
            }
            for item in suggestions
        ],
        "latest_run": {
            "status": latest.status,
            "window_start": latest.window_start,
            "window_end": latest.window_end,
            "finished_at": latest.finished_at,
            "error": latest.error,
        }
        if latest
        else None,
    }


def get_suggestion(db, suggestion_id):
    item = db.get(TopicSuggestion, suggestion_id)
    if item is None:
        raise HTTPException(404, "调研方向建议不存在")
    return item


def find_or_create_search(db, member, data):
    lookup = select(DiscoverySearch).where(DiscoverySearch.query == data.query).with_for_update()
    search = db.scalar(lookup)
    if search is None:
        try:
            with db.begin_nested():
                search = DiscoverySearch(**data.model_dump(), requested_by=member.id)
                db.add(search)
                db.flush()
        except IntegrityError:
            # Another approval or administrator may have created this search concurrently.
            search = db.scalar(lookup)
            if search is None:
                raise
        else:
            audit(db, member, "discovery.create", search.id)
    if search.category != data.category or search.provider != data.provider:
        raise HTTPException(409, "相同搜索词已用于其他类别或搜索来源，请修改搜索词")
    if not search.enabled:
        raise HTTPException(409, "相同搜索词已暂停，请先在搜索列表中启用")
    return search


@router.post("/{suggestion_id}/confirm")
def confirm(
    suggestion_id: str,
    data: ConfirmInput,
    member: Member = Depends(require_admin),
    db: Session = Depends(get_db),
):
    item = get_suggestion(db, suggestion_id)
    try:
        search_input = SearchInput(query=data.query, category=item.category, provider="google_news")
    except ValidationError as exc:
        raise HTTPException(422, "搜索词或方向类别不符合搜索配置要求") from exc
    if item.status == "pending":
        # Reserve the pending suggestion before the search is created in the same transaction.
        claimed = db.execute(
            update(TopicSuggestion)
            .where(TopicSuggestion.id == item.id, TopicSuggestion.status == "pending")
            .values(query=search_input.query)
        )
        if claimed.rowcount == 1:
            search = find_or_create_search(db, member, search_input)
            item.status, item.search_id, item.reviewed_at = "approved", search.id, now()
            audit(
                db, member, "topic_suggestion.confirm", item.id, {"search_id": search.id, "query": item.query}
            )
            db.commit()
            return {"status": item.status, "search_id": item.search_id}
        db.refresh(item)
    if item.status == "approved" and item.query == search_input.query:
        return {"status": item.status, "search_id": item.search_id}
    raise HTTPException(409, "这条调研方向建议已处理，请刷新后核对")


@router.post("/{suggestion_id}/dismiss")
def dismiss(suggestion_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    item = get_suggestion(db, suggestion_id)
    if item.status == "pending":
        dismissed = db.execute(
            update(TopicSuggestion)
            .where(TopicSuggestion.id == item.id, TopicSuggestion.status == "pending")
            .values(status="dismissed", reviewed_at=now())
        )
        if dismissed.rowcount == 1:
            audit(db, member, "topic_suggestion.dismiss", item.id)
            db.commit()
        else:
            db.refresh(item)
    if item.status == "dismissed":
        return {"status": item.status, "search_id": item.search_id}
    raise HTTPException(409, "已确认的方向不能忽略，请在搜索列表中管理")
