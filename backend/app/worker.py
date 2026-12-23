import logging
import fcntl
import json
from pydantic import ValidationError
from datetime import timedelta
from functools import partial
from urllib.parse import urlsplit

from celery import Celery
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .config import settings
from .db import SessionLocal
from .extraction import ImportFailure, TransientImportFailure, canonical_url, download, parse_document
from .models import (
    AuditEntry,
    Document,
    DocumentVersion,
    ImportTask,
    Source,
    now,
    GenerationTask,
    Member,
    CollectionItem,
    CollectionPlan,
)
from .paper_source import arxiv_id, resolve_paper
from . import generation
from .codex_provider import GenerationFailure
from .model_provider import run_model

logger = logging.getLogger(__name__)
celery = Celery(
    "industrial_intel",
    broker=settings.redis_url,
    include=[
        "app.collection_worker",
        "app.digest_worker",
        "app.figure_worker",
        "app.notifications",
        "app.discovery",
        "app.topic_discovery",
        "app.publication",
        "app.auxiliary_review",
        "app.source_updates",
    ],
)
celery.conf.update(
    beat_schedule={
        "auxiliary-review": {"task": "industrial_intel.auxiliary_review_tick", "schedule": 60.0},
        "article-publication": {"task": "industrial_intel.publication_tick", "schedule": 60.0},
        "draft-cleanup": {"task": "industrial_intel.draft_cleanup_tick", "schedule": 3600.0},
        "notification-delivery": {"task": "industrial_intel.notification_tick", "schedule": 60.0},
        "article-figures": {
            "task": "industrial_intel.article_figures_tick", "schedule": 300.0, "options": {"expires": 290}
        },
        "source-updates": {"task": "industrial_intel.source_update_tick", "schedule": 1800.0},
        "source-discovery": {"task": "industrial_intel.discovery_tick", "schedule": 300.0},
        "fixed-source-checks": {"task": "industrial_intel.collection_tick", "schedule": 60.0},
        "digest-periods": {"task": "industrial_intel.digest_tick", "schedule": 60.0},
    },
    timezone="UTC",
    task_serializer="json",
    task_routes={
        "industrial_intel.auxiliary_review": {"queue": "generation"},
        "industrial_intel.generate_article": {"queue": "generation"},
        "industrial_intel.generate_digest": {"queue": "generation"},
    },
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=100,
    task_time_limit=120,
    task_reject_on_worker_lost=True,
    broker_connection_retry_on_startup=True,
)


# 采集原文临时读取失败后的等待时间，键为已经读取的次数。
IMPORT_RETRY_DELAYS = {1: timedelta(minutes=10), 2: timedelta(hours=1)}
MAX_IMPORT_ATTEMPTS = 5


def dispatch(task_id: str) -> bool:
    try:
        import_document.apply_async(args=[task_id], retry=False)
        return True
    except Exception:
        logger.warning("Import dispatch unavailable; task remains queued", exc_info=True)
        return False


def store_document(db, raw: bytes, media: str, final_url: str, parsed=None):
    parsed = parsed if parsed is not None else parse_document(raw, media, final_url=final_url)
    url = canonical_url(final_url)
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    source = db.scalar(select(Source).where(Source.url == origin))
    if not source:
        source = Source(name=parts.hostname, url=origin)
        db.add(source)
        db.flush()
    document = db.scalar(select(Document).where(Document.canonical_url == url))
    if not document:
        document = Document(source_id=source.id, canonical_url=url, title=parsed["title"])
        db.add(document)
        db.flush()
    version = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.document_id == document.id,
            DocumentVersion.content_hash == parsed["content_hash"],
            DocumentVersion.parser_version == parsed["parser_version"],
        )
    )
    if version:
        return version
    raw_dir = settings.data_dir / "originals"
    raw_dir.mkdir(parents=True, exist_ok=True)
    filename = parsed["content_hash"] + (".pdf" if media == "application/pdf" else ".html")
    (raw_dir / filename).write_bytes(raw)
    version = DocumentVersion(
        document_id=document.id, final_url=url, media_type=media, raw_path=f"originals/{filename}", **parsed
    )
    db.add(version)
    db.flush()
    return version


def explicit_retry(db, task, action):
    return db.scalar(
        select(AuditEntry.id).where(AuditEntry.action == action, AuditEntry.target_id == task.id).limit(1)
    ) is not None


def morning_import_item(db, task):
    from .collection import MORNING_IMPORT_PREFIX

    for prefix in (MORNING_IMPORT_PREFIX, "collection-import:"):
        if task.request_key.startswith(prefix):
            item = db.get(CollectionItem, task.request_key.removeprefix(prefix))
            if item and item.import_id == task.id and item.config.get("morning_fallback"):
                return item
    return None


@celery.task(name="industrial_intel.import_document")
def import_document(task_id: str):
    from .collection import morning_fallback_hold

    with SessionLocal() as db:
        task = db.scalar(
            select(ImportTask)
            .where(ImportTask.id == task_id, ImportTask.status == "queued")
            .with_for_update()
        )
        if not task:
            return
        delay = IMPORT_RETRY_DELAYS.get(task.attempts)
        if delay and task.finished_at and now() < task.finished_at + delay:
            return
        item = morning_import_item(db, task)
        if item and (hold := morning_fallback_hold(item.config, now())) and not explicit_retry(
            db, task, "import.retry"
        ):
            task.status, task.error, task.finished_at = "failed", hold, now()
            db.commit()
            return
        claimed = db.execute(
            update(ImportTask)
            .where(ImportTask.id == task_id, ImportTask.status == "queued")
            .values(
                status="processing",
                started_at=now(),
                finished_at=None,
                error=None,
                attempts=ImportTask.attempts + 1,
            )
        )
        db.commit()
        if claimed.rowcount != 1:
            return
    try:
        with SessionLocal() as db:
            task = db.get(ImportTask, task_id)
            url = task.url
            fetch = download
            if item := morning_import_item(db, task):
                plan = db.get(CollectionPlan, item.plan_id)
                if not plan.enabled or plan.config["url"] != item.config["url"]:
                    raise ImportFailure("相近主题的采集来源已变更或暂停，需重新核对")
                fetch = partial(download, origin=urlsplit(plan.config["url"]).netloc)
        raw, media, final_url, parsed = resolve_paper(url, fetch(url), fetch)
        # A concurrent import of the same source may win a uniqueness constraint.
        for attempt in range(2):
            with SessionLocal() as db:
                try:
                    version = store_document(db, raw, media, final_url, parsed)
                    task = db.get(ImportTask, task_id)
                    task.version_id = version.id
                    task.status = "succeeded"
                    task.finished_at = now()
                    db.commit()
                    return
                except IntegrityError:
                    if attempt:
                        raise
    except Exception as exc:
        logger.exception("Import failed for task %s", task_id)
        reason = str(exc) if isinstance(exc, ImportFailure) else "解析或保存失败，请检查原文格式与后台日志"
        with SessionLocal() as db:
            task = db.get(ImportTask, task_id)
            task.status, task.error, task.finished_at = "failed", reason, now()
            delay = IMPORT_RETRY_DELAYS.get(task.attempts)
            collected = select(CollectionItem.id).where(CollectionItem.import_id == task_id).limit(1)
            if delay and isinstance(exc, TransientImportFailure) and db.scalar(collected):
                # 任务留在队列中，采集检查会定时提交，到时间后才重新读取。
                minutes = int(delay.total_seconds() // 60)
                task.status, task.error = "queued", f"{reason}；{minutes} 分钟后自动重试"
            db.commit()


def recover_tasks():
    """Recover tasks after a worker restart without duplicating completed imports."""
    with SessionLocal() as db:
        db.execute(
            update(ImportTask)
            .where(ImportTask.status == "processing", ImportTask.started_at < now() - timedelta(minutes=5))
            .values(status="failed", error="执行中断，可重新导入", finished_at=now())
        )
        db.commit()
        pending = db.scalars(select(ImportTask.id).where(ImportTask.status == "queued")).all()
    return sum(dispatch(task_id) for task_id in pending)


def dispatch_generation(task_id: str) -> bool:
    try:
        generate_article.apply_async(args=[task_id], retry=False)
        return True
    except Exception:
        logger.warning("Generation dispatch unavailable; task remains queued", exc_info=True)
        return False


def run_generation(task, run_dir):
    sections = task.source_snapshot.get("processing", {}).get("mode") == "sections"
    if task.provider == "codex" and not sections:
        return run_model(run_dir, task.provider, task.model, task.reasoning_effort)
    from .paper_generation import run_pipeline

    def call(directory, model, effort, timeout, max_tokens):
        return run_model(directory, task.provider, model, effort, timeout=timeout, max_tokens=max_tokens)

    return run_pipeline(task, run_dir, call)


@celery.task(
    name="industrial_intel.generate_article",
    soft_time_limit=1860,
    time_limit=1890,
    acks_late=False,
    reject_on_worker_lost=False,
)
def generate_article(task_id: str):
    from .collection import morning_fallback_hold
    from .model_account import automatic_task_waits

    # A host-wide application lock also covers accidental duplicate worker processes.
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with (settings.data_dir / "generation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            generate_article.apply_async(args=[task_id], countdown=15, retry=False)
            return
        with SessionLocal() as db:
            task = db.scalar(
                select(GenerationTask)
                .where(GenerationTask.id == task_id, GenerationTask.status == "queued")
                .with_for_update()
            )
            if not task or automatic_task_waits(db, task, now()):
                return
            if task.source_snapshot.get("morning_fallback") and task.source_snapshot.get(
                "morning_fallback_automatic", task.request_key.startswith("collection-generate:")
            ):
                # The originating collection item identifies the admission day, even when others reuse the task.
                origin_id = task.request_key.removeprefix("collection-generate:")
                item = db.get(CollectionItem, origin_id)
                hold = (
                    morning_fallback_hold(item.config, now())
                    if item else "相近主题缺少对应采集记录，需人工核对"
                )
                if hold and not explicit_retry(db, task, "generation.retry"):
                    task.status, task.error_code = "failed", "morning_fallback_hold"
                    task.error, task.finished_at = hold, now()
                    db.commit()
                    return
            claimed = db.execute(
                update(GenerationTask)
                .where(GenerationTask.id == task_id, GenerationTask.status == "queued")
                .values(
                    status="processing",
                    attempts=GenerationTask.attempts + 1,
                    started_at=now(),
                    error=None,
                    error_code=None,
                    usage=None,
                    validation=None,
                )
            )
            db.commit()
            if claimed.rowcount != 1:
                return
            task = db.get(GenerationTask, task_id)
            attempt = task.attempts
        run_dir = None
        try:
            if not settings.generation_enabled:
                raise GenerationFailure("disabled", "自动生成已停用")
            if (
                arxiv_id(task.source_snapshot.get("url", ""))
                or urlsplit(task.source_snapshot.get("url", "")).hostname == "papers.phmsociety.org"
            ) and task.source_snapshot.get("coverage") != "fulltext":
                raise GenerationFailure("fulltext_required", "任务冻结的是旧版论文摘要，请重新导入全文后生成")
            with SessionLocal() as db:
                member = db.get(Member, task.requested_by)
                if not member or not member.active or member.role != "admin":
                    raise GenerationFailure("member_disabled", "提交任务的管理员已停用或失去权限")
            with SessionLocal() as db:
                item = db.scalar(select(CollectionItem).where(CollectionItem.generation_id == task.id))
                if item:
                    plan = db.get(CollectionPlan, item.plan_id)
                    if not settings.collection_enabled or not plan.enabled:
                        raise GenerationFailure("collection_paused", "固定来源已暂停，未调用模型")
            run_dir = generation.prepare_run(task)
            raw, usage = run_generation(task, run_dir)
            with SessionLocal() as db:
                task = db.get(GenerationTask, task_id)
                task.usage = usage
                db.commit()
            with SessionLocal() as db:
                task = db.scalar(select(GenerationTask).where(GenerationTask.id == task_id).with_for_update())
                if task.status != "processing" or task.attempts != attempt:
                    return
                member = db.get(Member, task.requested_by)
                if not member.active or member.role != "admin":
                    raise GenerationFailure("member_disabled", "管理员权限已变更，未保存文章")
                generation.save_draft(db, task, raw, member)
                task.status, task.finished_at = "succeeded", now()
                db.commit()
        except Exception as exc:
            logger.exception("Generation failed for task %s", task_id)
            if isinstance(exc, GenerationFailure):
                code, reason = exc.code, str(exc)
            elif isinstance(exc, ValidationError):
                code, reason = "invalid_schema", "生成结果不符合文章格式，未保存文章；请检查任务结果"
            else:
                code, reason = "generation_error", "生成或保存失败，请检查任务日志；未自动重试"
            validation = None
            if isinstance(exc, ValidationError):
                validation = {
                    "schema_errors": [
                        {"path": ".".join(map(str, e["loc"])), "type": e["type"], "message": e["msg"]}
                        for e in exc.errors(include_input=False, include_url=False)[:20]
                    ]
                }
                reason += "；" + "、".join(e["path"] for e in validation["schema_errors"])
            with SessionLocal() as db:
                db.execute(
                    update(GenerationTask)
                    .where(
                        GenerationTask.id == task_id,
                        GenerationTask.status == "processing",
                        GenerationTask.attempts == attempt,
                    )
                    .values(
                        status="failed",
                        error_code=code,
                        error=reason,
                        validation=validation,
                        finished_at=now(),
                    )
                )
                db.commit()
        finally:
            if run_dir:
                with SessionLocal() as db:
                    task = db.get(GenerationTask, task_id)
                    execution_file = run_dir / "execution.json"
                    if task.attempts == attempt and task.usage is None and execution_file.is_file():
                        # A completed response may still fail JSON validation; preserve its reported usage.
                        execution = json.loads(execution_file.read_text())
                        if isinstance(execution.get("usage"), dict):
                            task.usage = execution["usage"]
                            db.commit()
                    result = generation.task_data(task)
                (run_dir / "result.json").write_text(
                    json.dumps(result, ensure_ascii=False, indent=2, default=str)
                )


def recover_generations():
    with SessionLocal() as db:
        # Never replay an interrupted model call automatically: its quota may already be consumed.
        db.execute(
            update(GenerationTask)
            .where(
                GenerationTask.status == "processing",
                GenerationTask.started_at < now() - timedelta(seconds=1920),
            )
            .values(
                status="failed",
                error_code="interrupted",
                error="生成执行中断，请核对日志后手动重试",
                finished_at=now(),
            )
        )
        db.commit()
        pending = db.scalars(select(GenerationTask.id).where(GenerationTask.status == "queued")).all()
    return sum(dispatch_generation(task_id) for task_id in pending)
