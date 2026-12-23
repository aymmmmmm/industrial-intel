"""One-off WeChat subscription delivery with explicit unknown-outcome handling."""

import json
import re
from datetime import timedelta
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo
import httpx
from httpx import HTTPStatusError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from . import login_throttle
from .auth import check_origin, require_admin, require_member, start_session
from .config import settings
from .content import audit
from .db import get_db, SessionLocal
from .models import (
    Member,
    WechatBinding,
    NotificationGrant,
    Notification,
    ReaderPreferences,
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    DigestVersion,
    now,
)
from .schemas import StrictModel
from .worker import celery

router = APIRouter()
Kind = Literal["daily", "weekly", "major"]
BEIJING = ZoneInfo("Asia/Shanghai")
DAILY_OTHER_DAY = "只发送北京时间本期当日的日报通知"
DAILY_SOURCE_UNVERIFIED = "无法核对本期全部已收录原文，未发送日报通知"


class DeliveryError(Exception):
    def __init__(self, message, uncertain=False, *, before_send=False, retryable=False, blocked=False):
        super().__init__(message)
        self.uncertain = uncertain
        self.before_send = before_send
        self.retryable = retryable
        self.blocked = blocked


class DailyDeliveryExpired(DeliveryError):
    def __init__(self):
        super().__init__(DAILY_OTHER_DAY, before_send=True)


def templates():
    try:
        value = json.loads(settings.wechat_templates_file.read_text())
        result = {}
        for kind in ("daily", "weekly", "major"):
            t = value.get(kind, {})
            fields = t.get("fields", {})
            template_id = t.get("id", "")
            if not isinstance(template_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,128}", template_id):
                continue
            if (
                isinstance(fields, dict)
                and fields
                and all(
                    (re.fullmatch(r"thing[0-9]+", k) and v in {"title", "kind"})
                    or (re.fullmatch(r"(?:time|date)[0-9]+", k) and v == "time")
                    for k, v in fields.items()
                )
            ):
                result[kind] = t
        return result
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def secret():
    try:
        p = settings.wechat_secret_file
        if p.stat().st_mode & 0o077:
            raise OSError()
        value = p.read_text().strip()
        if not value:
            raise OSError()
        return value
    except OSError:
        raise DeliveryError("AppSecret 未配置或文件权限不符合要求", before_send=True) from None


def configured():
    try:
        secret()
        return bool(templates())
    except DeliveryError:
        return False


def configuration_message():
    try:
        secret()
    except DeliveryError:
        return "服务端 AppSecret 尚未配置或不可读取；当前不会发送微信通知"
    if not templates():
        return "服务端密钥已配置，尚未配置可用订阅模板；当前不会发送微信通知"
    return (
        "发送已启用；每次订阅仅授权一条通知"
        if settings.wechat_sending_enabled
        else "微信配置已就绪，消息发送未启用"
    )


def notification_readiness(db):
    available = templates()
    enabled = settings.wechat_sending_enabled
    is_configured = configured()
    kinds = {}
    for kind in ("daily", "weekly", "major"):
        recipients = (
            select(Member.id)
            .join(ReaderPreferences)
            .where(Member.active.is_(True), getattr(ReaderPreferences, kind).is_(True))
        )
        bound = recipients.join(WechatBinding)
        template = available.get(kind)
        eligible = 0
        if template:
            ready = (
                bound.join(NotificationGrant, NotificationGrant.member_id == Member.id)
                .where(
                    NotificationGrant.kind == kind,
                    NotificationGrant.status == "accepted",
                    NotificationGrant.template_id == template["id"],
                )
                .distinct()
            )
            eligible = db.scalar(select(func.count()).select_from(ready.subquery()))
        kinds[kind] = {
            "template": bool(template),
            "subscribers": db.scalar(select(func.count()).select_from(recipients.subquery())),
            "bound": db.scalar(select(func.count()).select_from(bound.subquery())),
            "authorized": eligible,
            "ready": eligible if enabled and is_configured else 0,
        }
    return {
        "sending_enabled": enabled,
        "configuration": configuration_message(),
        "kinds": kinds,
    }


def wx_call(path, *, payload=None, params=None, sending=False):
    try:
        with httpx.Client(timeout=15, trust_env=False) as client:
            response = (
                client.post("https://api.weixin.qq.com" + path, json=payload, params=params)
                if payload is not None
                else client.get("https://api.weixin.qq.com" + path, params=params)
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError()
            return data
    except (httpx.HTTPError, ValueError) as exc:
        # A lost response is not proof of failed delivery; never automatically replay it.
        retryable = (
            not isinstance(exc, HTTPStatusError)
            or exc.response.status_code == 429
            or exc.response.status_code >= 500
        )
        raise DeliveryError(
            "微信响应未确认，请核对后处理" if sending else "微信服务暂不可用",
            uncertain=sending,
            before_send=not sending,
            retryable=not sending and retryable,
        ) from None


def send_message(binding, grant, item):
    template = templates().get(item.kind)
    if not template:
        raise DeliveryError("订阅模板暂不可用", before_send=True, blocked=True)
    if template["id"] != grant.template_id:
        raise DeliveryError("订阅模板已变化，请重新授权", before_send=True, blocked=True)
    token = wx_call(
        "/cgi-bin/stable_token",
        payload={
            "grant_type": "client_credential",
            "appid": settings.wechat_appid,
            "secret": secret(),
            "force_refresh": False,
        },
    )
    access_token = token.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        error_code = token.get("errcode")
        raise DeliveryError(
            "未取得微信发送凭据，未发送消息；错误码 "
            + str(error_code if error_code is not None else "unknown"),
            before_send=True,
            retryable=error_code in (None, -1),
        )
    current_template = templates().get(item.kind)
    if current_template != template:
        raise DeliveryError("订阅模板已变化或暂不可用", before_send=True, blocked=True)
    at = now().astimezone(BEIJING)
    if item.kind == "daily" and item.started_at.astimezone(BEIJING).date() != at.date():
        raise DailyDeliveryExpired()
    values = {
        "title": item.title if len(item.title) <= 20 else item.title[:19] + "…",
        "time": at.strftime("%Y-%m-%d %H:%M"),
        "kind": {"daily": "每日摘要", "weekly": "每周情报", "major": "重要文章"}[item.kind],
    }
    result = wx_call(
        "/cgi-bin/message/subscribe/send",
        params={"access_token": access_token},
        payload={
            "touser": binding.openid,
            "template_id": grant.template_id,
            "page": item.page,
            "miniprogram_state": settings.wechat_release_state,
            "lang": "zh_CN",
            "data": {
                k: {"value": values[v][:10] if k.startswith("date") else values[v]}
                for k, v in template["fields"].items()
            },
        },
        sending=True,
    )
    error_code = result.get("errcode")
    if type(error_code) is not int:
        raise DeliveryError("微信响应未确认，请核对后处理", uncertain=True)
    if error_code != 0:
        raise DeliveryError(f"微信拒绝发送，错误码 {error_code}")


@router.get("/api/reader/notifications")
def reader_status(member: Member = Depends(require_member), db: Session = Depends(get_db)):
    conf = configured()
    ts = templates() if conf else {}
    bound = db.get(WechatBinding, member.id) is not None
    grants = {
        k: db.scalar(
            select(func.count())
            .select_from(NotificationGrant)
            .where(
                NotificationGrant.member_id == member.id,
                NotificationGrant.kind == k,
                NotificationGrant.template_id == ts[k]["id"],
                NotificationGrant.status == "accepted",
            )
        )
        for k in ts
    }
    return {
        "configured": conf,
        "sending_enabled": settings.wechat_sending_enabled and conf,
        "bound": bound,
        "templates": {k: v["id"] for k, v in ts.items()},
        "grants": grants,
        "message": configuration_message(),
    }


class Bind(StrictModel):
    code: str = Field(min_length=1, max_length=256)


def wechat_openid(code):
    try:
        result = wx_call(
            "/sns/jscode2session",
            params={
                "appid": settings.wechat_appid,
                "secret": secret(),
                "js_code": code,
                "grant_type": "authorization_code",
            },
        )
    except DeliveryError as exc:
        raise HTTPException(503, str(exc)) from None
    openid = result.get("openid")
    if not isinstance(openid, str) or not openid or len(openid) > 128:
        raise HTTPException(422, "微信登录凭据无效，请重试")
    return openid


@router.post("/api/reader/wechat/login")
def wechat_login(data: Bind, request: Request, response: Response, db: Session = Depends(get_db)):
    """已绑定阅读账号的微信可直接登录；未绑定时返回 404，由小程序转到账号密码登录。"""
    check_origin(request)
    client = request.client.host if request.client else ""
    key = "wechat:" + client
    if login_throttle.blocked(key, client):
        raise HTTPException(429, "尝试次数过多，请稍后再试")
    try:
        openid = wechat_openid(data.code)
    except HTTPException as exc:
        if exc.status_code == 422:
            login_throttle.record_failure(key, client)
        raise
    member = db.scalar(select(Member).join(WechatBinding).where(WechatBinding.openid == openid))
    if not member:
        raise HTTPException(404, "这个微信还没有绑定阅读账号")
    if not member.active:
        raise HTTPException(403, "成员账号已停用")
    return start_session(member, response, db)


@router.post("/api/reader/notifications/bind")
def bind(data: Bind, member: Member = Depends(require_member), db: Session = Depends(get_db)):
    if not configured():
        raise HTTPException(503, "微信通知尚未配置")
    openid = wechat_openid(data.code)
    old = db.get(WechatBinding, member.id)
    other = db.scalar(select(WechatBinding).where(WechatBinding.openid == openid))
    if (other and other.member_id != member.id) or (old and old.openid != openid):
        raise HTTPException(409, "账号已绑定其他微信或此微信已有阅读账号")
    if not old:
        db.add(WechatBinding(member_id=member.id, openid=openid))
        audit(db, member, "wechat.bind", member.id)
        db.commit()
    return reader_status(member, db)


class Prepare(StrictModel):
    kind: Kind


@router.post("/api/reader/notifications/prepare")
def prepare(data: Prepare, member: Member = Depends(require_member), db: Session = Depends(get_db)):
    t = templates().get(data.kind) if configured() else None
    if not t or not db.get(WechatBinding, member.id):
        raise HTTPException(409, "请先完成通知配置和微信绑定")
    # A lost prepare response can be retried without creating another pending grant.
    db.scalar(select(Member.id).where(Member.id == member.id).with_for_update())
    at = now()
    old = db.scalar(
        select(NotificationGrant).where(
            NotificationGrant.member_id == member.id,
            NotificationGrant.kind == data.kind,
            NotificationGrant.template_id == t["id"],
            NotificationGrant.status == "pending",
            NotificationGrant.expires_at > at,
        ).order_by(NotificationGrant.created_at.desc(), NotificationGrant.id).limit(1)
    )
    if old:
        return {"id": old.id, "template_id": old.template_id}
    grant = NotificationGrant(
        member_id=member.id, kind=data.kind, template_id=t["id"], expires_at=at + timedelta(minutes=10)
    )
    db.add(grant)
    db.commit()
    return {"id": grant.id, "template_id": grant.template_id}


class Consent(StrictModel):
    result: Literal["accept", "reject", "ban", "filter"]


@router.post("/api/reader/notifications/grants/{grant_id}")
def consent(
    grant_id: str, data: Consent, member: Member = Depends(require_member), db: Session = Depends(get_db)
):
    grant = db.scalar(
        select(NotificationGrant)
        .where(NotificationGrant.id == grant_id, NotificationGrant.member_id == member.id)
        .with_for_update()
    )
    if not grant:
        raise HTTPException(404, "授权请求不存在")
    if grant.status != "pending":
        return {"status": grant.status}
    if grant.expires_at < now():
        raise HTTPException(409, "授权请求已过期，请重试")
    t = templates().get(grant.kind)
    if not t or t["id"] != grant.template_id:
        raise HTTPException(409, "通知模板已变更，请重新订阅")
    grant.status = "accepted" if data.result == "accept" else "rejected"
    audit(db, member, "wechat.consent", grant.id, {"result": data.result})
    db.commit()
    return {"status": grant.status}


class Confirm(Prepare):
    template_id: str = Field(min_length=1, max_length=128)
    receipt_id: UUID
    legacy_grant_id: UUID | None = None


def confirmed_receipt(entry: AuditEntry, member_id: str, details: dict):
    if entry.action != "wechat.consent" or entry.member_id != member_id or entry.details != details:
        raise HTTPException(409, "订阅回执与已记录的授权信息不一致")
    return {"id": entry.target_id, "status": "accepted"}


@router.post("/api/reader/notifications/confirm")
def confirm(data: Confirm, member: Member = Depends(require_member), db: Session = Depends(get_db)):
    member_id = member.id
    receipt_id = str(data.receipt_id)
    legacy_grant_id = str(data.legacy_grant_id) if data.legacy_grant_id else None
    audit_id = str(uuid5(NAMESPACE_URL, f"industrial-intel/wechat/confirm/{receipt_id}"))
    details = {
        "result": "accept",
        "kind": data.kind,
        "template_id": data.template_id,
        "receipt_id": receipt_id,
        "legacy_grant_id": legacy_grant_id,
    }
    recorded = db.get(AuditEntry, audit_id)
    if recorded:
        return confirmed_receipt(recorded, member_id, details)

    grant = None
    if legacy_grant_id:
        grant = db.scalar(
            select(NotificationGrant)
            .where(NotificationGrant.id == legacy_grant_id, NotificationGrant.member_id == member_id)
            .with_for_update()
        )
        if not grant:
            raise HTTPException(404, "原订阅授权不存在")
        if grant.kind != data.kind or grant.template_id != data.template_id:
            raise HTTPException(409, "订阅回执与原授权的类别或模板不一致")
        if grant.status not in {"pending", "accepted", "reserved", "consumed"}:
            raise HTTPException(409, "原订阅授权未被接受，请重新订阅")

    template = templates().get(data.kind) if configured() else None
    if not template or not db.get(WechatBinding, member_id):
        raise HTTPException(409, "请先完成通知配置和微信绑定")
    if template["id"] != data.template_id:
        raise HTTPException(409, "通知模板已变更，请重新订阅")

    if grant is None:
        grant = NotificationGrant(
            id=str(uuid5(NAMESPACE_URL, f"industrial-intel/wechat/grant/{member_id}/{receipt_id}")),
            member_id=member_id,
            kind=data.kind,
            template_id=data.template_id,
            status="accepted",
            expires_at=now(),
        )
        db.add(grant)
    elif grant.status == "pending":
        grant.status = "accepted"
    grant_id = grant.id
    db.add(
        AuditEntry(id=audit_id, member_id=member_id, action="wechat.consent", target_id=grant_id, details=details)
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        recorded = db.get(AuditEntry, audit_id)
        if recorded is None:
            raise
        return confirmed_receipt(recorded, member_id, details)
    return {"id": grant_id, "status": "accepted"}


def daily_rejection(db, issue, version, at):
    from .digests import daily_source_is_recent, only_morning_fallback

    if issue.window_end.astimezone(BEIJING).date() != at.astimezone(BEIJING).date():
        return DAILY_OTHER_DAY
    task = db.get(DigestTask, version.task_id)
    if not task:
        return "缺少本期已发布版本的原文记录，未发送日报通知"
    included = {article_id for theme in version.content["themes"] for article_id in theme["article_ids"]}
    articles = [source for source in task.source_snapshot["articles"] if source["id"] in included]
    if not included or included != {article["id"] for article in articles}:
        return DAILY_SOURCE_UNVERIFIED
    if issue.edition == "interim" and only_morning_fallback(articles):
        return "本期阶段摘要仅收录晨间补位稿，未发送微信通知"
    if not all(daily_source_is_recent(article, issue.window_end) for article in articles):
        return "本期有原文日期无法核对或不在期次当天及前七天内，未发送日报通知"
    return None


def digest_message_title(issue):
    """生成不超过 20 个字的期次标题；微信模板的标题字段最多 20 个字。"""
    start, end = (at.astimezone(BEIJING) for at in (issue.window_start, issue.window_end))
    label = "工业情报阶段摘要" if issue.edition == "interim" else "工业情报日报"
    if issue.kind == "weekly":
        return f"{start.month}月{start.day}日—{end.month}月{end.day}日工业情报周报"
    return f"{end.month}月{end.day}日{label}"


def expired(item, target, at):
    if item.kind == "weekly":
        # 周报按期次判断。补建的旧期次即使刚创建通知，也不再发送。
        return at - target.window_end > timedelta(days=7)
    return at - item.created_at > timedelta(days=2)


def target(db, kind, target_id, *, lock=False):
    model = Article if kind == "major" else DigestIssue
    obj = db.get(model, target_id, with_for_update=True if lock else None, populate_existing=lock)
    if kind == "major":
        version = (
            db.scalar(
                select(ArticleVersion).where(
                    ArticleVersion.article_id == target_id, ArticleVersion.number == obj.published_version
                )
            )
            if obj
            else None
        )
        page = "pages/article/index?id=" + target_id
    else:
        if obj and obj.kind != kind:
            return None
        version = (
            db.scalar(
                select(DigestVersion).where(
                    DigestVersion.issue_id == target_id, DigestVersion.number == obj.published_version
                )
            )
            if obj
            else None
        )
        page = "pages/report/index?id=" + target_id
    if not obj or obj.status != "published" or not version:
        return None
    if kind == "major":
        return obj, version.content["title"], page, None

    from .digests import issue_data

    try:
        if kind == "daily" and (rejection := daily_rejection(db, obj, version, now())):
            return obj, "", page, rejection
        issue_data(db, obj, public=True)
        return obj, digest_message_title(obj), page, None
    except HTTPException:
        return None
    except (AttributeError, KeyError, TypeError, ValueError):
        if kind != "daily":
            raise
        return obj, "", page, DAILY_SOURCE_UNVERIFIED


def enqueue(db, kind, target_id):
    found = target(db, kind, target_id, lock=True)
    if not found:
        raise HTTPException(409, "只有已发布且来源可读的内容才能通知")
    obj, title, page, rejection = found
    if rejection:
        return 0
    count = 0
    for member in db.scalars(
        select(Member)
        .join(ReaderPreferences)
        .where(Member.active.is_(True), getattr(ReaderPreferences, kind).is_(True))
    ):
        if db.scalar(
            select(Notification.id).where(
                Notification.member_id == member.id,
                Notification.kind == kind,
                Notification.target_id == target_id,
            )
        ):
            continue
        db.add(
            Notification(
                member_id=member.id,
                kind=kind,
                target_id=target_id,
                target_version=obj.published_version,
                title=title,
                page=page,
            )
        )
        count += 1
    return count


class Enqueue(Prepare):
    target_id: str = Field(min_length=36, max_length=36)


@router.post("/api/admin/notifications")
def queue(data: Enqueue, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    count = enqueue(db, data.kind, data.target_id)
    audit(db, member, "notifications.enqueue", data.target_id, {"kind": data.kind, "created": count})
    db.commit()
    return {"created": count}


@router.get("/api/admin/notifications")
def overview(_member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    return {
        "readiness": notification_readiness(db)["kinds"],
        "configured": configured(),
        "sending_enabled": settings.wechat_sending_enabled,
        "message": configuration_message(),
        "items": [
            {
                k: getattr(n, k)
                for k in (
                    "id",
                    "kind",
                    "target_id",
                    "title",
                    "page",
                    "status",
                    "error",
                    "attempts",
                    "created_at",
                    "finished_at",
                )
            }
            for n in db.scalars(select(Notification).order_by(Notification.created_at.desc()).limit(100))
        ],
    }


@router.post("/api/admin/notifications/{item_id}/retry")
def retry(item_id: str, member: Member = Depends(require_admin), db: Session = Depends(get_db)):
    item = db.scalar(select(Notification).where(Notification.id == item_id).with_for_update())
    if not item or item.status not in {"failed", "blocked"} or item.attempts >= 3:
        raise HTTPException(409, "仅确定失败或等待配置的通知可重试；送达未知的记录不可重发")
    item.status, item.error, item.next_attempt_at = "queued", None, now()
    audit(db, member, "notifications.retry", item.id)
    db.commit()
    return {"status": item.status}


def beijing_day(at):
    start = at.astimezone(BEIJING).replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def daily_slot_owner(db, item, at):
    start, end = beijing_day(at)
    sent_at = func.coalesce(Notification.started_at, Notification.finished_at, Notification.created_at)
    query = (
        select(Notification.status, DigestIssue.window_end)
        .outerjoin(DigestIssue, DigestIssue.id == Notification.target_id)
        .where(
            Notification.member_id == item.member_id,
            Notification.kind == "daily",
            Notification.id != item.id,
            Notification.status.in_(["sending", "sent", "unknown"]),
            sent_at >= start,
            sent_at < end,
        )
    )
    return db.execute(query.order_by(Notification.status == "sending", sent_at.desc()).limit(1)).first()


def newer_daily_pending(db, item, issue, at):
    _, end = beijing_day(at)
    newer = db.scalars(
        select(Notification.target_id)
        .join(DigestIssue, DigestIssue.id == Notification.target_id)
        .where(
            Notification.member_id == item.member_id,
            Notification.kind == "daily",
            Notification.status.in_(["queued", "blocked"]),
            DigestIssue.status == "published",
            DigestIssue.window_end > issue.window_end,
            DigestIssue.window_end < end,
        )
        .order_by(DigestIssue.window_end.desc())
    )
    for target_id in newer:
        if (found := target(db, "daily", target_id)) and not found[-1]:
            return True
    return False


def deliver(item_id, *, due_only=False):
    with SessionLocal() as db:
        member_id = db.scalar(select(Notification.member_id).where(Notification.id == item_id))
        if not member_id:
            return
        # Match the account-before-notification order of authenticated writes.
        member = db.scalar(select(Member).where(Member.id == member_id).with_for_update())
        item = db.scalar(select(Notification).where(Notification.id == item_id).with_for_update())
        if (
            not item
            or item.status not in {"queued", "blocked"}
            or (due_only and item.next_attempt_at > now())
        ):
            return
        item.next_attempt_at = now() + timedelta(minutes=5)
        prefs = db.get(ReaderPreferences, item.member_id)
        found = target(db, item.kind, item.target_id, lock=item.kind == "daily")
        if not member.active or not prefs or not getattr(prefs, item.kind) or not found:
            item.status, item.error = "cancelled", "账号停用、偏好关闭或内容已撤回"
            db.commit()
            return
        obj, title, page, rejection = found
        if item.kind == "daily":
            at = now()
            if not rejection and (owner := daily_slot_owner(db, item, at)):
                if owner.status == "sending" and owner.window_end and owner.window_end < obj.window_end:
                    item.error = "等待确认当天另一条日报通知的发送结果"
                    db.commit()
                    return
                rejection = "今天已有一条日报通知在发送、已发送或发送结果未知"
            if rejection:
                item.status, item.error, item.finished_at = "cancelled", rejection, at
                db.commit()
                return
            if newer_daily_pending(db, item, obj, at):
                item.error = "等待发送同一天较新的日报"
                db.commit()
                return
        if expired(item, obj, now()):
            item.status, item.error = "cancelled", "通知已过期，未发送旧内容"
            db.commit()
            return
        binding = db.get(WechatBinding, item.member_id)
        t = templates().get(item.kind)
        grant = (
            db.get(NotificationGrant, item.grant_id)
            if item.grant_id
            else db.scalar(
                select(NotificationGrant)
                .where(
                    NotificationGrant.member_id == item.member_id,
                    NotificationGrant.kind == item.kind,
                    NotificationGrant.status == "accepted",
                    NotificationGrant.template_id == (t or {}).get("id", ""),
                )
                .order_by(NotificationGrant.created_at)
                .with_for_update()
                .limit(1)
            )
        )
        if not settings.wechat_sending_enabled or not configured() or not binding or not grant:
            item.status, item.error = "blocked", "等待发送配置、微信绑定或一次性订阅授权"
            db.commit()
            return
        sending_at = now()
        if (
            item.kind == "daily"
            and obj.window_end.astimezone(BEIJING).date() != sending_at.astimezone(BEIJING).date()
        ):
            item.status, item.error, item.finished_at = "cancelled", DAILY_OTHER_DAY, sending_at
            db.commit()
            return
        item.title, item.page = title, page
        item.target_version = obj.published_version
        item.grant_id, grant.status = grant.id, "reserved"
        item.status, item.started_at, item.error = "sending", sending_at, None
        item.finished_at = None
        item.attempts += 1
        db.commit()
        failure = None
        try:
            send_message(binding, grant, item)
        except DeliveryError as exc:
            failure = exc
        except Exception:
            failure = DeliveryError("发送过程异常，未自动重试", uncertain=True)

        db.scalar(select(Member.id).where(Member.id == member_id).with_for_update())
        item = db.scalar(
            select(Notification)
            .where(Notification.id == item_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if not item or item.status != "sending" or item.started_at != sending_at:
            return
        if not failure:
            item.status, grant.status = "sent", "consumed"
        elif failure.before_send and not failure.uncertain:
            item.grant_id, grant.status = None, "accepted"
            item.status, item.error = "failed", str(failure)
            if isinstance(failure, DailyDeliveryExpired):
                item.status = "cancelled"
            elif item.attempts < 3:
                if failure.blocked:
                    item.status = "blocked"
                elif failure.retryable:
                    item.status = "queued"
                item.next_attempt_at = now() + timedelta(minutes=5)
        else:
            item.status, item.error = ("unknown" if failure.uncertain else "failed"), str(failure)
            grant.status = "consumed" if failure.uncertain else "reserved"
        item.finished_at = now()
        db.commit()


@celery.task(name="industrial_intel.notification_tick")
def tick():
    with SessionLocal() as db:
        stale_before = now() - timedelta(minutes=5)
        stale = list(
            db.execute(
                select(Notification.id, Notification.member_id).where(
                    Notification.status == "sending", Notification.started_at < stale_before
                )
            )
        )
        for item_id, member_id in stale:
            db.scalar(select(Member.id).where(Member.id == member_id).with_for_update())
            item = db.scalar(select(Notification).where(Notification.id == item_id).with_for_update())
            if item and item.status == "sending" and item.started_at < stale_before:
                item.status, item.error, item.finished_at = (
                    "unknown",
                    "发送执行中断，送达结果未知，未自动重试",
                    now(),
                )
                if item.grant_id:
                    grant = db.get(NotificationGrant, item.grant_id)
                    grant.status = "consumed"
            db.commit()
        ids = list(
            db.scalars(
                select(Notification.id)
                .where(Notification.status.in_(["queued", "blocked"]), Notification.next_attempt_at <= now())
                .order_by(Notification.created_at)
                .limit(2)
            )
        )
    for item_id in ids:
        deliver(item_id, due_only=True)
