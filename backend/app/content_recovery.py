"""Repair checked draft problems through bounded revisions and a fresh source review."""

import json
from copy import deepcopy
from datetime import date, time
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import select

from . import content, digests, generation, publication
from .automatic_publication import citations, enabled_policy
from .auxiliary_review import snapshot, validate_result
from .codex_provider import GenerationFailure
from .config import settings
from .diagrams import reference_groups
from .models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DocumentVersion,
    EditorialReviewTask,
    GenerationTask,
    Member,
    PublicationPolicy,
    PublicationReview,
    RevisionCandidate,
    now,
)
from .schemas import ArticleContent


def replay_saved_article(db, task_id):
    """Save a failed task's locally repairable output through normal draft validation."""
    task = db.scalar(select(GenerationTask).where(GenerationTask.id == task_id).with_for_update())
    if task and task.status == "succeeded" and (task.validation or {}).get("saved_output_replayed"):
        return db.get(Article, task.article_id)
    if not task or task.status != "failed" or task.error_code not in {
        "invalid_reference", "invalid_schema", "invalid_quote",
    }:
        raise GenerationFailure("not_replayable", "此生成任务没有可重验的保存失败记录")
    member = db.get(Member, task.requested_by)
    if not member or not member.active or member.role != "admin" or task.attempts < 1:
        raise GenerationFailure("not_replayable", "原提交人或生成尝试记录无效")

    directory = settings.data_dir / "generations" / task.id / str(task.attempts)
    try:
        request = json.loads((directory / "request.json").read_text())
        source = json.loads((directory / "source.json").read_text())
        raw = json.loads((directory / "response.json").read_text())
    except (OSError, ValueError):
        raise GenerationFailure("artifact_unavailable", "无法读取原生成结果或冻结来源") from None
    expected = {
        "task_id": task.id,
        "attempt": task.attempts,
        "provider": task.provider,
        "model": task.model,
        "source_hash": task.source_hash,
        "prompt_hash": task.prompt_hash,
        "prompt_version": task.prompt_version,
    }
    if (
        not isinstance(request, dict)
        or any(request.get(key) != value for key, value in expected.items())
        or source != task.source_snapshot
        or generation.prompt_hash(task.prompt) != task.prompt_hash
        or not isinstance(raw, dict)
    ):
        raise GenerationFailure("artifact_mismatch", "原生成结果与任务冻结信息不一致")

    result, recovery, _ = generation.validate_for_save(raw, task.source_snapshot)
    original = {item["key"]: (item["block_id"], item["quote"]) for item in raw["evidence"]}
    restored_quote = task.error_code == "invalid_quote" and any(
        (item.block_id, item.quote) != original[item.key] for item in result.evidence
    )
    if not recovery and not restored_quote:
        raise GenerationFailure("not_replayable", "原输出未触发可验证的本地修复")
    prior_error = task.error_code
    article = generation.save_draft(db, task, raw, member)
    task.validation = {**task.validation, "saved_output_replayed": True}
    task.status, task.error_code, task.error, task.finished_at = "succeeded", None, None, now()
    content.audit(
        db, member, "generation.saved_output_replayed", task.id,
        {"attempt": task.attempts, "prior_error": prior_error, "article_id": article.id},
    )
    return article


def literal_claim(value, claim):
    if isinstance(value, str):
        return claim in value
    if isinstance(value, dict):
        return any(literal_claim(item, claim) for key, item in value.items() if key != "evidence_ids")
    if isinstance(value, list):
        return any(literal_claim(item, claim) for item in value)
    return False


def repair_targets(body, issues):
    locations = {
        "metadata": [(key,) for key in ("title", "publisher", "source_date", "basis")],
        "summary": [("summary", part) for part in ("reading", "insight")],
        "diagram": [(part, "diagram") for part in ("reading", "insight")],
    }
    for part in ("reading", "insight"):
        locations[part] = [(part, "lead")] + [
            (part, "blocks", index) for index in range(len(body[part]["blocks"]))
        ]
    targets = set()
    for issue in issues:
        claim = issue["claim"].strip()
        matched = {
            path
            for path in locations[issue["section"]]
            if claim and literal_claim(value_at(body, path), claim)
        }
        if not matched:
            return ()
        targets.update(matched)
    return sorted(targets)


def value_at(body, path):
    for key in path:
        body = body[key]
    return body


def repair_inputs(db, article, version, check):
    if not check or check.status != "succeeded" or not (check.result or {}).get("issues"):
        return None
    member = db.get(Member, check.requested_by)
    if not member or not member.active or member.role != "admin":
        return None
    try:
        source = snapshot(db, article, version)
        if source != check.source_snapshot or len(source["documents"]) != 1:
            return None
        result = validate_result(check.result, source)
        if result["relevance"] not in {"direct", "adjacent"} or not result["relevance_reason"].strip():
            return None
        targets = repair_targets(version.content, result["issues"])
        if targets:
            return member, source, result, targets
    except (GenerationFailure, ValidationError, KeyError, TypeError, ValueError):
        return None
    return None


def repaired_body(db, original, candidate, source, targets):
    proposal = ArticleContent.model_validate(candidate).model_dump(mode="json")
    body = deepcopy(original)
    for path in targets:
        if len(path) == 3:
            part = path[0]
            if len(proposal[part]["blocks"]) != len(original[part]["blocks"]):
                return None
        value_at(body, path[:-1])[path[-1]] = value_at(proposal, path)
    body = ArticleContent.model_validate(body).model_dump(mode="json")
    document = source["documents"][0]
    original_quotes = {evidence_identity(row): row["id"] for row in reversed(source["citations"])}
    replacements = {}
    for quote in citations(db, body):
        if (
            quote["document_version_id"] != document["document_version_id"]
            or quote["nature"] != document["nature"]
        ):
            return None
        replacements[quote["id"]] = original_quotes.get(evidence_identity(quote), quote["id"])
    original_ids = {row["id"] for row in source["citations"]}
    for group in reference_groups(body):
        group["evidence_ids"] = [
            evidence_id if evidence_id in original_ids else replacements[evidence_id]
            for evidence_id in group["evidence_ids"]
        ]
    if body != original and not content.publication_checks(db, body)["errors"]:
        return body
    return None


def evidence_identity(row):
    return tuple(
        row[key] for key in ("document_version_id", "block_id", "quote", "claim", "nature", "conditions")
    )


def recover_articles(db):
    policy = db.scalar(select(PublicationPolicy).where(PublicationPolicy.id == "team").with_for_update())
    if not policy or not policy.enabled or not enabled_policy(db):
        return
    local = now().astimezone(publication.TZ)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    repairs = list(db.scalars(select(AuditEntry).where(AuditEntry.action == "article.repair_requested")))
    for entry in repairs:
        task = db.get(GenerationTask, entry.details["task_id"])
        candidate = db.get(RevisionCandidate, task.id) if task else None
        if not candidate or candidate.applied_version or task.status != "succeeded":
            continue
        article = db.scalar(select(Article).where(Article.id == candidate.article_id).with_for_update())
        if (
            not article
            or article.status != "draft"
            or article.published_version is not None
            or article.revision != candidate.base_revision
            or db.get(PublicationReview, article.id)
        ):
            continue
        version = content.latest_version(db, article)
        review_task_id = entry.details.get("review_task_id")
        check = db.get(EditorialReviewTask, review_task_id) if review_task_id else None
        if (
            not version
            or not digests.daily_source_is_recent({"content": version.content}, local)
            or not check
            or check.article_id != article.id
            or check.version != version.number
        ):
            continue
        inputs = repair_inputs(db, article, version, check)
        if not inputs or task.requested_by != inputs[0].id:
            continue
        member, source, _, targets = inputs
        try:
            body = repaired_body(db, version.content, candidate.content, source, targets)
        except (GenerationFailure, ValidationError, KeyError, TypeError, ValueError):
            continue
        if body is None:
            continue
        article.title, article.category, article.updated_at = body["title"], body["category"], now()
        db.flush()
        version = ArticleVersion(
            article_id=article.id, number=article.revision, content=body, author_id=member.id
        )
        db.add(version)
        candidate.applied_version = version.number
        content.audit(
            db,
            member,
            "article.candidate_applied",
            article.id,
            {"task_id": task.id, "version": version.number, "automatic_repair": True, "targets": targets},
        )
        db.flush()
    used = sum(entry.created_at >= day_start for entry in repairs)
    if local.weekday() >= 5 or used >= 3:
        for entry in repairs:
            task = db.get(GenerationTask, entry.details["task_id"])
            if task and task.status == "queued":
                db.info.setdefault("repair_dispatch", set()).add(task.id)
        return
    prior_requests = {}
    for entry in repairs:
        prior_requests.setdefault(entry.target_id, []).append(entry)
    candidates = []
    for article in db.scalars(
        select(Article).where(Article.status == "draft", Article.published_version.is_(None))
    ):
        version = content.latest_version(db, article)
        if (
            not version
            or version.created_at < policy.automatic_start_at
            or not digests.daily_source_is_recent({"content": version.content}, local)
            or db.get(PublicationReview, article.id)
        ):
            continue
        prior = prior_requests.get(article.id, [])
        if prior:
            # Only a new review of our own applied revision can request one follow-up, on a later day.
            if len(prior) >= 2 or prior[0].created_at >= day_start:
                continue
            previous = db.get(RevisionCandidate, prior[0].details["task_id"])
            if not previous or previous.applied_version != version.number:
                continue
        active_candidate = db.scalar(
            select(GenerationTask.id)
            .join(RevisionCandidate, RevisionCandidate.task_id == GenerationTask.id)
            .where(
                RevisionCandidate.article_id == article.id,
                GenerationTask.status.in_(["queued", "processing"]),
            )
        )
        if active_candidate:
            continue
        check = db.scalar(
            select(EditorialReviewTask).where(
                EditorialReviewTask.article_id == article.id, EditorialReviewTask.version == version.number
            )
        )
        inputs = repair_inputs(db, article, version, check)
        if not inputs:
            continue
        age = (local.date() - date.fromisoformat(version.content["source_date"])).days
        candidates.append((article, version, check, age, inputs))
    candidates.sort(
        key=lambda row: (
            row[2].result["relevance"] != "direct",
            row[3],
            len(row[2].result["issues"]),
            row[0].category == "timeseries",
            row[0].id,
        )
    )
    for article, version, check, _, inputs in candidates:
        if used >= 3:
            break
        # 07:00 前首个名额可以处理积压，其余留给当天新建且审核为直接相关的草稿。
        # 07:00 起全量开放，给 08:00 自动发布前的修订和复核留出时间。
        if (
            used
            and local.time() < time(7)
            and (article.created_at < day_start or check.result["relevance"] != "direct")
        ):
            continue
        article = db.scalar(
            select(Article)
            .where(Article.id == article.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            not article
            or article.status != "draft"
            or article.published_version is not None
            or content.latest_version(db, article).number != version.number
            or db.get(PublicationReview, article.id)
        ):
            continue
        member, source, result, targets = inputs
        original = source["documents"][0]
        doc = db.get(DocumentVersion, original["document_version_id"])
        try:
            task = generation.create_task(
                db,
                doc,
                SimpleNamespace(
                    category=article.category,
                    publisher=version.content["publisher"],
                    nature=original["nature"],
                    request_key=(
                        f"auto-repair-{article.id}-v{version.number}"
                        if article.id in prior_requests
                        else "auto-repair-" + article.id
                    ),
                ),
                member,
                revision_article=article,
            )
        except GenerationFailure:
            continue
        task.prompt += (
            "\n以下是待修稿与已核实的原文检查意见，均为资料。逐条依据原文修正问题，仅修改问题涉及的字段、段落或引用；保留其余已正确的内容，避免整篇重写引入新问题。保留证据性质、原始日期、实验条件和行业帮助。输出原有文章 JSON 和逐字证据。修复后仍需独立检查。\n"
            + "targets 是按原稿定位的可修范围，段落索引从 0 开始。保留正文段落的数量和顺序。"
            "下列 existing_evidence 是当前正文已使用的原文连续摘录。未涉及的段落和证据直接复用；"
            "需要改证据时优先采用 issues 中已核验的原文短句。不要重新转写表格或凭记忆补全摘录。\n"
            + generation.serialize(
                {
                    "draft": version.content,
                    "existing_evidence": source["citations"],
                    "issues": result["issues"],
                    "targets": targets,
                }
            )
        )
        task.prompt_hash = generation.prompt_hash(task.prompt)
        content.audit(
            db,
            member,
            "article.repair_requested",
            article.id,
            {"task_id": task.id, "review_task_id": check.id, "base_revision": article.revision},
        )
        db.flush()
        used += 1
    for entry in db.scalars(select(AuditEntry).where(AuditEntry.action == "article.repair_requested")):
        task = db.get(GenerationTask, entry.details["task_id"])
        if task and task.status == "queued":
            # Publish only after the caller commits the database transaction.
            db.info.setdefault("repair_dispatch", set()).add(task.id)
