"""Fail-closed, version-bound eligibility for automatic publication."""

from datetime import datetime
from types import SimpleNamespace

from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy import select

from . import content, digests, generation
from .auth import utc
from .codex_provider import GenerationFailure
from .config import settings
from .models import (
    Article,
    ArticleVersion,
    AuditEntry,
    DigestIssue,
    DigestTask,
    DigestVersion,
    DocumentVersion,
    EditorialReviewTask,
    Evidence,
    Member,
    PublicationPolicy,
    now,
)


def enabled_policy(db):
    policy = db.get(PublicationPolicy, "team")
    return policy if policy and policy.automatic_enabled and policy.automatic_start_at else None


def current_version(db, task):
    if task.digest_id:
        issue = db.get(DigestIssue, task.digest_id)
        return digests.latest_version(db, issue) if issue else None
    article = db.get(Article, task.article_id)
    return content.latest_version(db, article) if article else None


def citations(db, body):
    rows = []
    for eid in content.referenced_ids(body):
        evidence = db.get(Evidence, eid)
        if not evidence:
            raise GenerationFailure("missing_evidence", "文章引用的证据已不可用")
        doc = db.get(DocumentVersion, evidence.document_version_id)
        block = next((b for b in doc.blocks if b["id"] == evidence.block_id), None) if doc else None
        if not block or not evidence.quote.strip() or evidence.quote not in block["text"]:
            raise GenerationFailure("invalid_quote", "证据不是原文对应块中的连续摘录")
        if evidence.nature == "abstract":
            raise GenerationFailure("abstract_only", "仅摘要依据留待人工核对，不自动发布")
        rows.append(
            {
                k: getattr(evidence, k)
                for k in ("id", "document_version_id", "block_id", "quote", "claim", "nature", "conditions")
            }
        )
    return rows


def new_warnings_after_repair(db, article, check, issues):
    """返回自动修订后可以只记录的意见：复审对未改动句子新提的表述类提醒。"""
    from .content_recovery import repair_targets

    applied = db.scalars(
        select(AuditEntry.details).where(
            AuditEntry.action == "article.candidate_applied", AuditEntry.target_id == article.id
        )
    )
    if not any(d.get("version") == check.version and d.get("automatic_repair") for d in applied):
        return []
    earlier = db.scalars(
        select(EditorialReviewTask)
        .where(
            EditorialReviewTask.article_id == article.id,
            EditorialReviewTask.version < check.version,
            EditorialReviewTask.status == "succeeded",
        )
        .order_by(EditorialReviewTask.version.desc())
    ).all()
    if not earlier:
        return []
    reviewed_body = earlier[0].source_snapshot["article"]
    raised = [issue["claim"].strip() for review in earlier for issue in review.result["issues"]]

    def is_new_warning(issue):
        claim = issue["claim"].strip()
        repeated = any(claim in old or old in claim for old in raised)
        # 同一部分的上一版正文中已有这句话，说明它不是本次修订写入的内容。
        return (
            issue["severity"] == "warning"
            and issue["kind"] == "wording"
            and not repeated
            and bool(repair_targets(reviewed_body, [issue]))
        )

    return [issue for issue in issues if is_new_warning(issue)]


def result_reason(db, check, source, *, article=None):
    from .auxiliary_review import validate_result

    if not check:
        return "等待自动检查"
    if check.status in {"queued", "processing"}:
        return "自动检查排队中" if check.status == "queued" else "正在对照来源检查"
    if check.status != "succeeded":
        return check.error or "自动检查失败，留待审核"
    member = db.get(Member, check.requested_by)
    if not member or not member.active or member.role != "admin":
        return "检查任务管理员已停用"
    if check.source_snapshot != source:
        return "正文或来源已变化，旧检查结果不能放行"
    result = validate_result(check.result, source)
    issues = result["issues"]
    if article and issues:
        accepted = new_warnings_after_repair(db, article, check, issues)
        issues = [issue for issue in issues if issue not in accepted]
    if issues:
        return "；".join(i["explanation"] for i in issues)
    if article and (
        result["relevance"] not in {"direct", "adjacent"} or not result["relevance_reason"].strip()
    ):
        return "未确认与工业分析、时序、PHM或工业智能体相关"
    return ""


def article_review(db, article, version, human_review):
    # A human hold applies across later versions until explicitly cleared.
    if human_review and (human_review.decision == "hold" or human_review.version == version.number):
        return human_review
    policy = enabled_policy(db)
    if not policy or utc(version.created_at) < utc(policy.automatic_start_at):
        return human_review
    check = db.scalar(
        select(EditorialReviewTask).where(
            EditorialReviewTask.article_id == article.id, EditorialReviewTask.version == version.number
        )
    )
    from .auxiliary_review import snapshot

    try:
        source = snapshot(db, article, version)
        reason = result_reason(db, check, source, article=article)
    except (GenerationFailure, ValidationError, KeyError, TypeError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, GenerationFailure) else "来源或检查记录不完整，留待审核"
    # 没有拦截原因时，剩余意见都是修订后放行的新提醒。
    accepted = check.result["issues"] if not reason else []
    note = reason or check.result["summary"]
    if accepted:
        note = "已放行修订后的新提醒：" + "；".join(i["explanation"] for i in accepted)
    return SimpleNamespace(
        version=version.number,
        decision="automatic" if not reason else "pending",
        relevance=(check.result or {}).get("relevance", "unknown") if check else "unknown",
        reviewed_by=check.requested_by if check else version.author_id,
        reviewed_at=check.finished_at if check and check.finished_at else version.created_at,
        note=note,
        accepted_warnings=len(accepted),
        automatic_error=reason,
        automatic_review_id=check.id if check else None,
    )


DIGEST_REVIEW_RULES = """
汇总的 generation_warnings 是生成阶段留下的核对线索。逐条对照正文和来源，并独立核对其余内容。
正文已准确交代厂商自述、验证范围、样本限制或原始日期时，无须将这些限制列为问题。
只将正文仍存在的具体错误、缺失限制、证据不足或会造成误读的表述列入 issues。
如果正文已恰当处理所有线索且未发现其他具体问题，issues 返回空列表。
"""


def verify_primary_date(article):
    sources = article["sources"]
    if len({ref["document_version_id"] for ref in sources}) == 1:
        dates = {ref.get("source_date") for ref in sources if ref.get("source_date")}
        if dates and dates != {article["content"]["source_date"]}:
            raise GenerationFailure(
                "date_mismatch", f"文章日期与引用原文的发布日期不符：{article['content']['title']}"
            )


def digest_snapshot(db, issue, version, *, legacy_weekly=False):
    task = db.get(DigestTask, version.task_id)
    checks = digests.source_checks(db, task.source_snapshot)
    if checks["errors"] or checks["warnings"]:
        raise GenerationFailure("source_changed", "；".join(checks["errors"] + checks["warnings"]))
    digests.validate_content(version.content, task.source_snapshot)
    if not version.content["themes"]:
        raise GenerationFailure("empty_digest", "没有可发布主题，保留空期次")
    documents, evidence = {}, []
    for article in task.source_snapshot["articles"]:
        if issue.kind == "weekly":
            verify_primary_date(article)
        article_citations = citations(db, article["content"])
        # The frozen source references must still match the evidence used in the published version.
        frozen = {s["id"]: s for s in article["sources"]}
        for ref in article_citations:
            if any(frozen.get(ref["id"], {}).get(k) != ref[k] for k in ref):
                raise GenerationFailure("source_changed", "来源证据已变化，需重新生成汇总")
            doc = db.get(DocumentVersion, ref["document_version_id"])
            item = documents.setdefault(
                doc.id,
                {
                    "document_version_id": doc.id,
                    "title": doc.title,
                    "url": doc.final_url,
                    "coverage": "cited_blocks",
                    "blocks": [],
                },
            )
            if ref["block_id"] not in {b["id"] for b in item["blocks"]}:
                item["blocks"].append(next(b for b in doc.blocks if b["id"] == ref["block_id"]))
        evidence.extend(article_citations)
    if issue.kind == "daily":
        for doc_id in documents:
            doc = db.get(DocumentVersion, doc_id)
            ref = next(ref for ref in evidence if ref["document_version_id"] == doc_id)
            article = next(
                article
                for article in task.source_snapshot["articles"]
                if any(source["document_version_id"] == doc_id for source in article["sources"])
            )
            documents[doc_id] = generation.source_snapshot(
                doc,
                SimpleNamespace(
                    category=article["content"]["category"],
                    publisher=article["content"]["publisher"],
                    nature=ref["nature"],
                ),
            )
    if not documents:
        raise GenerationFailure("missing_source", "汇总缺少可核对的原文引用")
    digest_sources = task.source_snapshot
    if issue.kind == "weekly" and not legacy_weekly:
        # 原文日期元数据缺失时，保留完整正文供审核核对发布日期。
        for doc_id, item in documents.items():
            doc = db.get(DocumentVersion, doc_id)
            item["source_date"] = doc.published_date.isoformat() if doc.published_date else None
            if doc.published_date is None:
                item.update(coverage="all_blocks", blocks=doc.blocks)
        # 正文块和图解已按证据编号引用。每条证据只保存一次，保留来源日期及定位信息。
        articles = []
        for article in digest_sources["articles"]:
            refs = article["sources"]
            articles.append(
                {
                    **{k: v for k, v in article.items() if k != "sources"},
                    "evidence_ids": [ref["id"] for ref in refs],
                }
            )
        digest_sources = {**digest_sources, "articles": articles}
        evidence = list({ref["id"]: ref for ref in evidence}.values())
    value = {
        "digest_id": issue.id,
        "version": version.number,
        "article": version.content,
        "digest_sources": digest_sources,
        "documents": list(documents.values()),
        "citations": evidence,
    }
    warnings = (task.validation or {}).get("generation_warnings")
    if warnings:
        value["generation_warnings"] = warnings
    if len(generation.serialize(value)) > settings.digest_max_source_chars:
        raise GenerationFailure("source_too_long", "汇总检查输入超过上限，留待人工核对；未截断资料")
    return value


def digest_scope(db, issue, version):
    policy = enabled_policy(db)
    if not policy:
        return "自动发布已暂停"
    if issue.automatic_hold:
        return "已人工暂停自动发布"
    if issue.status != "draft":
        return "已发布" if issue.status == "published" else "空期次或已撤回"
    if not version:
        latest = digests.latest_task(db, issue)
        return (latest.error if latest and latest.status == "failed" else None) or "尚未完成生成"
    if utc(issue.window_end) < utc(policy.automatic_start_at):
        return "历史期次不自动补发"
    task = db.get(DigestTask, version.task_id)
    latest = digests.latest_task(db, issue)
    if latest and (latest.id != task.id or latest.status in {"queued", "processing"}):
        return "本期存在更新的生成任务，旧版本不自动发布"
    catchup = (
        issue.kind == "daily"
        and issue.edition == "interim"
        and db.scalar(
            select(AuditEntry.id).where(
                AuditEntry.action == "digest.catchup_created",
                AuditEntry.details["issue_id"].as_string() == issue.id,
            )
        )
    )
    if (issue.edition != "scheduled" and not catchup) or not task.automatic:
        return "手动生成的汇总保留人工发布"
    if version.number != 1 and not audited_repair(db, issue, version, task):
        return "汇总已修改或重新生成，留待人工审核"
    if task.status != "succeeded":
        return task.error or "生成尚未通过检查"
    warnings = (task.validation or {}).get("generation_warnings")
    if not isinstance(warnings, list) or any(not isinstance(warning, str) for warning in warnings):
        return "缺少有效的生成检查记录，留待审核"
    return ""


def audited_repair(db, issue, version, task):
    if issue.kind not in {"daily", "weekly"} or issue.first_published_at:
        return False
    repair = db.scalar(
        select(AuditEntry)
        .where(
            AuditEntry.action == ("digest.review_correction" if issue.kind == "weekly" else "digest.repair"),
            AuditEntry.target_id == issue.id,
        )
        .order_by(AuditEntry.created_at.desc())
        .limit(1)
    )
    if not repair:
        return False
    previous = db.scalar(
        select(DigestVersion).where(
            DigestVersion.issue_id == issue.id, DigestVersion.number == version.number - 1
        )
    )
    if not previous or previous.task_id != task.id:
        return False
    details = repair.details
    if issue.kind == "weekly":
        old_check = (
            db.get(EditorialReviewTask, details.get("review_id")) if details.get("review_id") else None
        )
        if not (
            old_check
            and old_check.digest_id == issue.id
            and old_check.version == previous.number
            and old_check.status == "succeeded"
            and task.source_hash == generation.prompt_hash(generation.serialize(task.source_snapshot))
            and (old_check.result or {}).get("issues")
            and details.get("previous_content_hash")
            == generation.prompt_hash(generation.serialize(previous.content))
            and details.get("review_hash") == generation.prompt_hash(generation.serialize(old_check.result))
        ):
            return False
    return (
        details.get("version") == version.number
        and details.get("previous_version") == version.number - 1
        and details.get("task_id") == task.id
        and details.get("source_hash") == task.source_hash
        and details.get("content_hash") == generation.prompt_hash(generation.serialize(version.content))
    )


def same_window_boundary(frozen_value, boundary):
    if not isinstance(frozen_value, str):
        return False
    try:
        frozen_at = datetime.fromisoformat(frozen_value)
    except ValueError:
        return False
    return frozen_at.tzinfo is not None and frozen_at == utc(boundary)


def verify_daily_cards(db, issue, version, task):
    frozen = task.source_snapshot
    if not (
        issue.kind == "daily"
        and task.automatic
        and task.provider == "local"
        and task.model == digests.DAILY_CARDS_VERSION
        and task.validation == {"method": digests.DAILY_CARDS_VERSION, "generation_warnings": []}
        and version.number == 1
        and frozen["kind"] == issue.kind
        and frozen["edition"] == issue.edition
        and same_window_boundary(frozen.get("window_start"), issue.window_start)
        and same_window_boundary(frozen.get("window_end"), issue.window_end)
        and generation.prompt_hash(generation.serialize(frozen)) == task.source_hash
    ):
        return "汇总期次、版本或冻结来源不一致，留待审核"
    member = db.get(Member, task.requested_by)
    if not member or not member.active or member.role != "admin":
        return "汇总日程管理员已停用"
    checks = digests.source_checks(db, frozen)
    if checks["errors"] or checks["warnings"]:
        return "；".join(checks["errors"] + checks["warnings"])
    seen = digests.published_daily_events(db, issue)
    for article in frozen["articles"]:
        current = db.get(Article, article["id"])
        original = db.get(ArticleVersion, article["version_id"])
        if (
            not original
            or (original.article_id, original.number, original.content)
            != (article["id"], article["version"], article["content"])
            or current.event_id != article["event_id"]
        ):
            return "文章内容与冻结的已发布版本不一致"
        if article["event_id"] in seen:
            return "同一事件已在重叠日报时段发布"
        seen.add(article["event_id"])
        verify_primary_date(article)
        citations(db, original.content)
        refs = content.article_data(db, current, original)["sources"]
        if jsonable_encoder(refs) != article["sources"]:
            return "文章引用、原文地址或证据已变化"
    if not frozen["articles"] or version.content != digests.daily_card_content(issue, frozen):
        return "日报正文与已发布文章的短版解读、洞察不一致"
    return ""


def reviewed_digest_snapshot(db, issue, version, check):
    articles = check.source_snapshot.get("digest_sources", {}).get("articles", []) if check else []
    legacy_weekly = bool(issue.kind == "weekly" and articles and "sources" in articles[0])
    return digest_snapshot(db, issue, version, legacy_weekly=legacy_weekly)


def digest_state(db, issue, version):
    scope = digest_scope(db, issue, version)
    check = (
        db.scalar(
            select(EditorialReviewTask).where(
                EditorialReviewTask.digest_id == issue.id, EditorialReviewTask.version == version.number
            )
        )
        if version
        else None
    )
    reason = scope
    if not reason:
        try:
            task = db.get(DigestTask, version.task_id)
            if task.prompt_version == digests.DAILY_CARDS_VERSION:
                reason = verify_daily_cards(db, issue, version, task)
            else:
                source = reviewed_digest_snapshot(db, issue, version, check)
                reason = result_reason(db, check, source)
        except (GenerationFailure, ValidationError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, GenerationFailure) else "来源或检查记录不完整，留待审核"
    from .auxiliary_review import task_data

    return {
        "ready": not reason,
        "reason": reason or "检查通过，等待自动发布",
        "hold": issue.automatic_hold,
        "check": task_data(check, version.number) if check else None,
    }


def enqueue_digests(db):
    if not enabled_policy(db) or not settings.generation_enabled:
        return
    from .auxiliary_review import PROMPT, ReviewOutput

    for issue in db.scalars(
        select(DigestIssue)
        .where(DigestIssue.status == "draft")
        .order_by(DigestIssue.window_end, DigestIssue.id)
        .with_for_update()
    ):
        version = digests.latest_version(db, issue)
        if digest_scope(db, issue, version):
            continue
        task = db.get(DigestTask, version.task_id)
        if task.prompt_version == digests.DAILY_CARDS_VERSION:
            continue
        check = db.scalar(
            select(EditorialReviewTask).where(
                EditorialReviewTask.digest_id == issue.id, EditorialReviewTask.version == version.number
            )
        )
        if check:
            continue
        check = EditorialReviewTask(
            digest_id=issue.id,
            version=version.number,
            requested_by=task.requested_by,
            provider=settings.generation_provider,
            model=settings.generation_model,
            reasoning_effort=settings.generation_effort,
            prompt=PROMPT
            + "\n这是日报或周报的发布前检查，只输出审核 JSON，不生成新正文。核对汇总窗口、引用的文章版本、主题覆盖、日期与比较口径。"
            + DIGEST_REVIEW_RULES,
            output_schema=ReviewOutput.model_json_schema(),
            source_snapshot={},
        )
        try:
            check.source_snapshot = digest_snapshot(db, issue, version)
        except GenerationFailure as exc:
            check.status, check.error_code, check.error, check.finished_at = (
                "failed",
                exc.code,
                str(exc),
                now(),
            )
        db.add(check)
        db.flush()
        content.audit(
            db,
            db.get(Member, task.requested_by),
            "digest.check_requested",
            issue.id,
            {"task_id": check.id, "version": version.number},
        )


def publish_digests(db, at):
    policy = db.scalar(select(PublicationPolicy).where(PublicationPolicy.id == "team").with_for_update())
    if not policy or not policy.automatic_enabled:
        return []
    published = []
    for issue in db.scalars(
        select(DigestIssue)
        .where(DigestIssue.status == "draft")
        .order_by(DigestIssue.window_end, DigestIssue.id)
        .with_for_update()
    ):
        version = digests.latest_version(db, issue)
        if digest_scope(db, issue, version):
            continue
        task = db.get(DigestTask, version.task_id)
        # Lock source publication state through this transaction, so withdrawal cannot race the check.
        list(
            db.scalars(
                select(Article)
                .where(Article.id.in_([a["id"] for a in task.source_snapshot["articles"]]))
                .order_by(Article.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        state = digest_state(db, issue, version)
        if not state["ready"]:
            continue
        if task.prompt_version == digests.DAILY_CARDS_VERSION:
            member = db.get(Member, task.requested_by)
            verification = {
                "method": digests.DAILY_CARDS_VERSION,
                "assembly_task_id": task.id,
                "source_hash": task.source_hash,
            }
        else:
            check = db.get(EditorialReviewTask, state["check"]["id"])
            member = db.get(Member, check.requested_by)
            verification = {"review_task_id": check.id}
        issue.status, issue.published_version, issue.updated_at = "published", version.number, at
        issue.first_published_at = issue.first_published_at or at
        content.audit(
            db,
            member,
            "digest.publish",
            issue.id,
            {
                "version": version.number,
                "evidence_reviewed": False,
                "review_mode": "automatic",
                **verification,
                "source_warnings": [],
            },
        )
        from .notifications import enqueue

        db.flush()
        enqueue(db, issue.kind, issue.id)
        published.append(issue.id)
    return published
