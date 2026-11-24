"""Resolve original and editorially selected figures for a published article's cited documents."""

import hashlib
from io import BytesIO

import qrcode
from sqlalchemy import select

from .article_images import read_document_images
from .content import referenced_ids
from .models import Evidence
from .supplemental_figures import supplemental_links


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


def source_qr(article_id, version_id, key):
    # The API accepts a stored reference ID only. Callers cannot supply a QR destination.
    manifest = read_document_images(version_id)
    supplements = supplemental_links(article_id, version_id, manifest.get("supplemental_links", ()))
    for row in [*manifest.get("links", []), *supplements]:
        url = row["source_url"]
        if _source_key(url) == key and len(url.encode("utf-8")) <= 2000:
            output = BytesIO()
            qr = qrcode.QRCode(box_size=8, border=4)
            qr.add_data(url)
            qr.make_image().save(output, format="PNG")
            return output.getvalue()
    return None


def _reference(article_id, doc_id, link):
    ref = {field: link[field] for field in ("caption", "source_url", "preview_url", "preview_kind") if field in link}
    if len(link["source_url"].encode("utf-8")) <= 2000:
        key = _source_key(link["source_url"])
        ref["source_qr_url"] = f"/api/reader/articles/{article_id}/figure-links/{doc_id}/{key}/qr.png"
    return ref


def reader_figures(article_id, document_ids):
    images, references, supplements = [], [], []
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
            ref = _reference(article_id, doc_id, link)
            if ref not in references:
                references.append(ref)
        linked = supplemental_links(article_id, doc_id, manifest.get("supplemental_links", ()))
        supplements.extend(_reference(article_id, doc_id, link) for link in linked)
    shown = {(image["caption"], image["source_url"]) for image in images}
    references = [ref for ref in references if (ref["caption"], ref["source_url"]) not in shown]
    references.sort(key=lambda ref: not ref.get("preview_url"))
    references = references[:2]
    shown.update((ref["caption"], ref["source_url"]) for ref in references)
    original_previews = {ref["preview_url"] for ref in references if ref.get("preview_url")}
    for ref in supplements:
        identity = (ref["caption"], ref["source_url"])
        if ref.get("preview_url") not in original_previews and identity not in shown:
            references.append(ref)
            shown.add(identity)
            if ref.get("preview_url"):
                original_previews.add(ref["preview_url"])
    return {"images": images, "image_references": references}
