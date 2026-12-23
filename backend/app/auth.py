import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import LoginSession, Member, now


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return f"scrypt${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    _, salt, expected = stored.split("$")
    actual = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return hmac.compare_digest(actual, expected)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def utc(value: datetime):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def member_data(member):
    return {
        "id": member.id,
        "username": member.username,
        "display_name": member.display_name,
        "role": member.role,
        "active": member.active,
        "must_change_password": member.must_change_password,
    }


def start_session(member, response, db):
    """登录验证通过后创建会话，账号密码登录和微信登录共用。"""
    token = secrets.token_urlsafe(32)
    record = LoginSession(
        member_id=member.id,
        token_hash=token_hash(token),
        csrf_token=secrets.token_urlsafe(32),
        expires_at=now() + timedelta(hours=settings.session_hours),
    )
    db.add(record)
    db.commit()
    response.set_cookie(
        "intel_session",
        token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        max_age=settings.session_hours * 3600,
        path="/api",
    )
    return {
        "member": member_data(member),
        "csrf_token": record.csrf_token,
        "expires_at": utc(record.expires_at),
    }


def require_member(request: Request, db: Session = Depends(get_db)) -> Member:
    token = request.cookies.get("intel_session", "")
    login = db.scalar(select(LoginSession).where(LoginSession.token_hash == token_hash(token)))
    if not login or utc(login.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(401, "请登录后继续")
    writing = request.method not in {"GET", "HEAD", "OPTIONS"}
    member_query = select(Member).where(Member.id == login.member_id)
    if writing:
        member_query = member_query.with_for_update()
    member = db.scalar(member_query.execution_options(populate_existing=True))
    # A password reset may have removed this session while the member lock was awaited.
    if writing and not db.scalar(select(LoginSession.id).where(LoginSession.id == login.id)):
        raise HTTPException(401, "会话已失效，请重新登录")
    if not member or not member.active:
        raise HTTPException(403, "成员账号已停用")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        check_origin(request)
        if not hmac.compare_digest(request.headers.get("x-csrf-token", ""), login.csrf_token):
            raise HTTPException(403, "页面会话已变化，请刷新后重试")
    if member.must_change_password and request.url.path not in {
        "/api/auth/session",
        "/api/auth/password",
        "/api/auth/logout",
    }:
        raise HTTPException(428, "请先修改初始密码")
    request.state.login = login
    return member


def optional_member(request: Request, db: Session = Depends(get_db)) -> Member | None:
    """Published reading is public; invalid sessions must not expose personal state."""
    if not request.cookies.get("intel_session"):
        return None
    try:
        return require_member(request, db)
    except HTTPException as exc:
        if exc.status_code in {401, 428}:
            return None
        raise


def check_origin(request: Request):
    origin = request.headers.get("origin")
    if origin and origin not in settings.allowed_origins.split(","):
        raise HTTPException(403, "不允许此页面来源执行操作")


def require_admin(member: Member = Depends(require_member)) -> Member:
    if member.role != "admin":
        raise HTTPException(403, "此操作需要管理员权限")
    return member
