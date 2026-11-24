"""Resolve figures only from evidence cited by the reader's published article."""

import hashlib
from io import BytesIO

import qrcode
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


def _source_key(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:20]


def source_qr(version_id, key):
    # The API accepts a stored reference ID only. Callers cannot supply a QR destination.
    for row in read_document_images(version_id).get("links", []):
        url = row["source_url"]
        if _source_key(url) == key and len(url.encode("utf-8")) <= 2000:
            output = BytesIO()
            qr = qrcode.QRCode(box_size=8, border=4)
            qr.add_data(url)
            qr.make_image().save(output, format="PNG")
            return output.getvalue()
    return None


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
            ref = {k: link[k] for k in ("caption", "source_url", "preview_url", "preview_kind") if k in link}
            if len(link["source_url"].encode("utf-8")) <= 2000:
                key = _source_key(link["source_url"])
                ref["source_qr_url"] = f"/api/reader/articles/{article_id}/figure-links/{doc_id}/{key}/qr.png"
            if ref not in references:
                references.append(ref)
    shown = {(image["caption"], image["source_url"]) for image in images}
    references = [ref for ref in references if (ref["caption"], ref["source_url"]) not in shown]
    return {"images": images, "image_references": references[:2]}
