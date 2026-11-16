from fastapi import HTTPException
from sqlalchemy import select

from .diagrams import reference_groups
from .models import ArticleVersion, AuditEntry, DocumentVersion, Evidence


def latest_version(db, article):
    return db.scalar(
        select(ArticleVersion)
        .where(ArticleVersion.article_id == article.id)
        .order_by(ArticleVersion.number.desc())
        .limit(1)
    )


def check_revision(article, revision):
    if article.revision != revision:
        raise HTTPException(409, "文章已被其他操作更新，请重新加载后编辑")


def referenced_ids(content):
    return list(dict.fromkeys(e for item in reference_groups(content) for e in item["evidence_ids"]))


def evidence_data(db, evidence):
    version = db.get(DocumentVersion, evidence.document_version_id)
    block = next(b for b in version.blocks if b["id"] == evidence.block_id)
    return {
        "id": evidence.id,
        "document_version_id": version.id,
        "block_id": evidence.block_id,
        "quote": evidence.quote,
        "claim": evidence.claim,
        "nature": evidence.nature,
        "conditions": evidence.conditions,
        "source_title": version.title,
        "url": version.final_url,
        "source_date": version.published_date,
        "locator": block["locator"],
    }


def publication_checks(db, content):
    errors, warnings = [], []
    for key, label in [("publisher", "发布机构"), ("basis", "证据性质")]:
        if not content[key].strip():
            errors.append(f"缺少{label}")
    for key, label in [("reading", "解读"), ("insight", "洞察")]:
        if not content["summary"][key].strip():
            errors.append(f"缺少首页短版{label}")
        section = content[key]
        if not section["lead"].strip() or not section["blocks"]:
            errors.append(f"{label}需要一句话判断和正文")
        for i, block in enumerate(section["blocks"], 1):
            meaningful = (
                block["text"].strip()
                if block["type"] == "paragraph"
                else any(x.strip() for x in block["items"])
                if block["type"] == "list"
                else bool(block["headers"])
                and all(h.strip() for h in block["headers"])
                and any(cell.strip() for row in block["rows"] for cell in row)
            )
            if not meaningful:
                errors.append(f"{label}第 {i} 块内容为空")
            if key == "reading" and not block["evidence_ids"]:
                errors.append(f"解读第 {i} 块缺少原文证据")
    ids = referenced_ids(content)
    if not ids:
        errors.append("文章至少需要一条原文证据")
    for evidence_id in ids:
        evidence = db.get(Evidence, evidence_id)
        if not evidence:
            errors.append("存在无法找到的证据引用")
        elif evidence.nature in {"vendor", "preprint", "abstract"}:
            warnings.append(
                {
                    "vendor": "含厂商自述，人工核对是否保留收益口径与限制。",
                    "preprint": "含预印本依据，人工核对文章是否说明发表状态。",
                    "abstract": "含仅摘要依据，不得据此补充未读到的实验细节。",
                }[evidence.nature]
            )
    if not content["source_date"]:
        warnings.append("原始发布日期未知，发布后继续显示未知，不能替换为采集日期。")
    warnings.append("自动检查仅覆盖结构和引用完整性；事实、数字、单位和行业判断须人工对照原文。")
    return {"errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}


def audit(db, member, action, target_id, details=None):
    db.add(AuditEntry(member_id=member.id, action=action, target_id=target_id, details=details or {}))


def article_data(db, article, version):
    content = version.content
    return {
        "id": article.id,
        "event_id": article.event_id,
        "status": article.status,
        "revision": article.revision,
        "version": version.number,
        "published_version": article.published_version,
        "first_published_at": article.first_published_at,
        "updated_at": article.updated_at,
        "content": content,
        "sources": [
            evidence_data(db, e)
            for key in referenced_ids(content)
            if (e := db.get(Evidence, key)) is not None
        ],
    }


def publish_version(db, article, version, member, at, *, automatic_review_id=None):
    """Apply a checked publication within the caller's transaction."""
    checks = publication_checks(db, version.content)
    if checks["errors"]:
        raise HTTPException(422, {"message": "文章未通过发布检查", **checks})
    if article.status != "published" or article.published_version != version.number:
        article.status, article.published_version = "published", version.number
        article.first_published_at = article.first_published_at or at
        article.updated_at = at
        audit(
            db,
            member,
            "article.publish",
            article.id,
            {
                "version": version.number,
                "evidence_reviewed": automatic_review_id is None,
                "review_mode": "automatic" if automatic_review_id else "manual",
                "review_task_id": automatic_review_id,
            },
        )
