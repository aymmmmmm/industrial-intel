import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base, UTCDateTime


def now():
    return datetime.now(timezone.utc)


def new_id():
    return str(uuid.uuid4())


class Identity:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class Member(Identity, Base):
    __tablename__ = "members"
    username: Mapped[str] = mapped_column(String(80), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(20), default="member")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime())


class LoginSession(Identity, Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class Source(Identity, Base):
    __tablename__ = "sources"
    name: Mapped[str] = mapped_column(String(250))
    url: Mapped[str] = mapped_column(Text, unique=True)
    kind: Mapped[str] = mapped_column(String(40), default="manual")
    language: Mapped[str] = mapped_column(String(20), default="unknown")


class Document(Identity, Base):
    __tablename__ = "documents"
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"))
    canonical_url: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)


class DocumentVersion(Identity, Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "content_hash", "parser_version", name="uq_document_version_parser"),
    )
    parser_version: Mapped[str] = mapped_column(String(30), default="v1", server_default="v1")
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"))
    content_hash: Mapped[str] = mapped_column(String(64))
    final_url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    published_date: Mapped[date | None] = mapped_column(Date)
    media_type: Mapped[str] = mapped_column(String(100))
    raw_path: Mapped[str] = mapped_column(Text)
    blocks: Mapped[list] = mapped_column(JSON)
    warnings: Mapped[list] = mapped_column(JSON, default=list)


class ImportTask(Identity, Base):
    __tablename__ = "import_tasks"
    url: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    request_key: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    version_id: Mapped[str | None] = mapped_column(ForeignKey("document_versions.id"))
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class Event(Identity, Base):
    __tablename__ = "events"
    event_key: Mapped[str] = mapped_column(String(500), unique=True)
    title: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(40))


class Evidence(Identity, Base):
    __tablename__ = "evidence"
    document_version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id"))
    block_id: Mapped[str] = mapped_column(String(40))
    quote: Mapped[str] = mapped_column(Text)
    claim: Mapped[str] = mapped_column(Text)
    nature: Mapped[str] = mapped_column(String(40))
    conditions: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(ForeignKey("members.id"))


class Article(Identity, Base):
    __tablename__ = "articles"
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"), unique=True)
    title: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(40), index=True)
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    published_version: Mapped[int | None] = mapped_column(Integer)
    first_published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    __mapper_args__ = {"version_id_col": revision}


class ArticleVersion(Identity, Base):
    __tablename__ = "article_versions"
    __table_args__ = (UniqueConstraint("article_id", "number"),)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"))
    number: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict] = mapped_column(JSON)
    author_id: Mapped[str] = mapped_column(ForeignKey("members.id"))


class AuditEntry(Identity, Base):
    __tablename__ = "audit_entries"
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"))
    action: Mapped[str] = mapped_column(String(80))
    target_id: Mapped[str] = mapped_column(String(36))
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class GenerationTask(Identity, Base):
    __tablename__ = "generation_tasks"
    document_version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id"), index=True)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    request_key: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(20), default="codex", server_default="codex")
    model: Mapped[str] = mapped_column(String(100))
    reasoning_effort: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(80))
    source_hash: Mapped[str] = mapped_column(String(64))
    source_snapshot: Mapped[dict] = mapped_column(JSON)
    prompt_hash: Mapped[str] = mapped_column(String(64))
    prompt: Mapped[str] = mapped_column(Text)
    output_schema: Mapped[dict] = mapped_column(JSON)
    article_id: Mapped[str | None] = mapped_column(ForeignKey("articles.id"))
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    validation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class RevisionCandidate(Base):
    __tablename__ = "revision_candidates"
    task_id: Mapped[str] = mapped_column(ForeignKey("generation_tasks.id"), primary_key=True)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), index=True)
    base_revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict | None] = mapped_column(JSON)
    applied_version: Mapped[int | None] = mapped_column(Integer)


class CollectionPlan(Identity, Base):
    __tablename__ = "collection_plans"
    name: Mapped[str] = mapped_column(String(200), unique=True)
    config: Mapped[dict] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    next_check_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now, index=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)


class CollectionRun(Identity, Base):
    __tablename__ = "collection_runs"
    plan_id: Mapped[str] = mapped_column(ForeignKey("collection_plans.id"), index=True)
    config: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    discovered: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    raw_path: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class CollectionItem(Identity, Base):
    __tablename__ = "collection_items"
    plan_id: Mapped[str] = mapped_column(ForeignKey("collection_plans.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("collection_runs.id"))
    identity_key: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    listed_date: Mapped[date | None] = mapped_column(Date)
    config: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(30), default="discovered", index=True)
    reason: Mapped[str | None] = mapped_column(Text)
    import_id: Mapped[str | None] = mapped_column(ForeignKey("import_tasks.id"))
    generation_id: Mapped[str | None] = mapped_column(ForeignKey("generation_tasks.id"))
    duplicate_of: Mapped[str | None] = mapped_column(ForeignKey("collection_items.id"))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class CollectionContent(Base):
    __tablename__ = "collection_content"
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    item_id: Mapped[str] = mapped_column(ForeignKey("collection_items.id"), unique=True)


class CollectionBudget(Base):
    __tablename__ = "collection_budgets"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    reserved: Mapped[int] = mapped_column(Integer, default=0)


class DigestIssue(Identity, Base):
    __tablename__ = "digest_issues"
    __table_args__ = (UniqueConstraint("kind", "window_start", "window_end", name="uq_digest_period"),)
    kind: Mapped[str] = mapped_column(String(20))
    edition: Mapped[str] = mapped_column(String(20), default="scheduled", server_default="scheduled")
    window_start: Mapped[datetime] = mapped_column(UTCDateTime())
    window_end: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    timezone: Mapped[str] = mapped_column(String(40), default="Asia/Shanghai")
    automatic_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(24), default="draft")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    published_version: Mapped[int | None] = mapped_column(Integer)
    first_published_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    __mapper_args__ = {"version_id_col": revision}


class DigestTask(Identity, Base):
    __tablename__ = "digest_tasks"
    issue_id: Mapped[str] = mapped_column(ForeignKey("digest_issues.id"), index=True)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    automatic: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(20), default="codex", server_default="codex")
    model: Mapped[str] = mapped_column(String(100))
    reasoning_effort: Mapped[str] = mapped_column(String(20))
    prompt_version: Mapped[str] = mapped_column(String(80))
    source_hash: Mapped[str] = mapped_column(String(64))
    source_snapshot: Mapped[dict] = mapped_column(JSON)
    prompt_hash: Mapped[str] = mapped_column(String(64))
    prompt: Mapped[str] = mapped_column(Text)
    output_schema: Mapped[dict] = mapped_column(JSON)
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    validation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class DigestVersion(Identity, Base):
    __tablename__ = "digest_versions"
    __table_args__ = (UniqueConstraint("issue_id", "number", name="uq_digest_version"),)
    issue_id: Mapped[str] = mapped_column(ForeignKey("digest_issues.id"))
    number: Mapped[int] = mapped_column(Integer)
    task_id: Mapped[str] = mapped_column(ForeignKey("digest_tasks.id"))
    content: Mapped[dict] = mapped_column(JSON)
    author_id: Mapped[str] = mapped_column(ForeignKey("members.id"))


class DigestSchedule(Base):
    __tablename__ = "digest_schedule"
    id: Mapped[str] = mapped_column(String(20), primary_key=True, default="team")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    config: Mapped[dict] = mapped_column(JSON)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    next_daily: Mapped[datetime] = mapped_column(UTCDateTime())
    next_weekly: Mapped[datetime] = mapped_column(UTCDateTime())
    last_error: Mapped[str | None] = mapped_column(Text)


class ReaderArticleState(Base):
    __tablename__ = "reader_article_states"
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"), primary_key=True)
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), primary_key=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    favorite_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class ReaderPreferences(Base):
    __tablename__ = "reader_preferences"
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"), primary_key=True)
    daily: Mapped[bool] = mapped_column(Boolean, default=False)
    major: Mapped[bool] = mapped_column(Boolean, default=False)
    weekly: Mapped[bool] = mapped_column(Boolean, default=False)


class TopicFollow(Base):
    __tablename__ = "topic_follows"
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"), primary_key=True)
    topic_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    topic: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class WechatBinding(Base):
    __tablename__ = "wechat_bindings"
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"), primary_key=True)
    openid: Mapped[str] = mapped_column(String(128), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class NotificationGrant(Identity, Base):
    __tablename__ = "notification_grants"
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    template_id: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())


class Notification(Identity, Base):
    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("member_id", "kind", "target_id", name="uq_notification_delivery"),)
    member_id: Mapped[str] = mapped_column(ForeignKey("members.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    target_id: Mapped[str] = mapped_column(String(36))
    target_version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    page: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    grant_id: Mapped[str | None] = mapped_column(ForeignKey("notification_grants.id"), unique=True)
    next_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class DiscoverySearch(Identity, Base):
    __tablename__ = "discovery_searches"
    query: Mapped[str] = mapped_column(String(300), unique=True)
    category: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(30), default="gdelt")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    next_check_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(24), default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(Integer, default=0)


class DiscoveryCandidate(Identity, Base):
    __tablename__ = "discovery_candidates"
    search_id: Mapped[str] = mapped_column(ForeignKey("discovery_searches.id"))
    identity_key: Mapped[str] = mapped_column(String(64), unique=True)
    url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    listed_date: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), default="pending")
    original_url: Mapped[str | None] = mapped_column(Text)
    import_id: Mapped[str | None] = mapped_column(ForeignKey("import_tasks.id"))


class TopicDiscoveryRun(Identity, Base):
    __tablename__ = "topic_discovery_runs"
    day: Mapped[date] = mapped_column(Date, unique=True)
    window_start: Mapped[datetime] = mapped_column(UTCDateTime())
    window_end: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(24), default="running")
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class TopicSuggestion(Identity, Base):
    __tablename__ = "topic_suggestions"
    run_id: Mapped[str] = mapped_column(ForeignKey("topic_discovery_runs.id"))
    title: Mapped[str] = mapped_column(String(120))
    reason: Mapped[str] = mapped_column(Text)
    query: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(40))
    evidence: Mapped[list] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    search_id: Mapped[str | None] = mapped_column(ForeignKey("discovery_searches.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class CollectionSettings(Base):
    __tablename__ = "collection_settings"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    daily_generation_limit: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    __mapper_args__ = {"version_id_col": revision}


class CollectionBatch(Base):
    __tablename__ = "collection_batches"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    item_ids: Mapped[list] = mapped_column(JSON)
    result: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class PublicationPolicy(Base):
    __tablename__ = "publication_policy"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    automatic_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    automatic_start_at: Mapped[datetime | None] = mapped_column(UTCDateTime())


class PublicationReview(Base):
    __tablename__ = "publication_reviews"
    article_id: Mapped[str] = mapped_column(ForeignKey("articles.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    relevance: Mapped[str] = mapped_column(String(20))
    decision: Mapped[str] = mapped_column(String(20))
    note: Mapped[str] = mapped_column(Text)
    reviewed_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    reviewed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)


class EditorialReviewTask(Identity, Base):
    __tablename__ = "editorial_review_tasks"
    __table_args__ = (
        UniqueConstraint("article_id", "version", name="uq_editorial_review_version"),
        UniqueConstraint("digest_id", "version", name="uq_digest_review_version"),
        CheckConstraint("(article_id IS NULL) <> (digest_id IS NULL)", name="ck_review_one_target"),
    )
    article_id: Mapped[str | None] = mapped_column(ForeignKey("articles.id"), index=True)
    digest_id: Mapped[str | None] = mapped_column(ForeignKey("digest_issues.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    requested_by: Mapped[str] = mapped_column(ForeignKey("members.id"))
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(100))
    reasoning_effort: Mapped[str] = mapped_column(String(20))
    source_snapshot: Mapped[dict] = mapped_column(JSON)
    prompt: Mapped[str] = mapped_column(Text)
    output_schema: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
    usage: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
