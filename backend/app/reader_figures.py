"""Resolve figures only from evidence cited by the reader's published article."""

from sqlalchemy import select

from .article_images import read_document_images
from .content import referenced_ids
from .models import Evidence


def document_ids_by_article(db, versions):
    evidence_ids = {v.article_id: referenced_ids(v.content) for v in versions}
    keys = list(dict.fromkeys(key for ids in evidence_ids.values() for key in ids))
    documents = {}
    for start in range(0, len(keys), 500):
        rows = db.execute(
            select(Evidence.id, Evidence.document_version_id).where(
                Evidence.id.in_(keys[start : start + 500])
            )
        )
        documents.update((key, doc_id) for key, doc_id in rows)
    return {
        article_id: list(dict.fromkeys(documents[key] for key in ids if key in documents))
        for article_id, ids in evidence_ids.items()
    }


def reader_figures(article_id, document_ids):
    images, references = [], []
    for doc_id in document_ids:
        manifest = read_document_images(doc_id)
        for image in manifest.get("images", []):
            if len(images) < 2:
                images.append(
                    {
                        "url": f"/api/reader/articles/{article_id}/images/{doc_id}/{image['key']}",
                        **{
                            field: image.get(field, "")
                            for field in ("caption", "source_url", "attribution", "license")
                        },
                    }
                )
        for link in manifest.get("links", []):
            if link not in references:
                references.append({field: link[field] for field in ("caption", "source_url")})
    shown = {(image["caption"], image["source_url"]) for image in images}
    references = [ref for ref in references if (ref["caption"], ref["source_url"]) not in shown]
    return {"images": images, "image_references": references[:2]}
