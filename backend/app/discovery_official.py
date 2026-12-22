"""Admit a verified first-party product announcement to the regular generation queue."""

import hashlib
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import collection
from .config import settings
from .extraction import canonical_url, download, ImportFailure
from .models import CollectionItem, CollectionPlan, CollectionRun, now

AGGREGATORS = {"bing.com", "news.google.com", "news.yahoo.com", "news.google.cn"}


def publisher_origin(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or any(host == h or host.endswith("." + h) for h in AGGREGATORS):
        raise ImportFailure("请填写发布机构官网的 HTTPS 公告栏目和原文链接")
    return parts.netloc


def listing_links(listing):
    host = publisher_origin(listing)
    raw, _, final = download(
        listing,
        accepted_media=frozenset({"text/html", "application/xhtml+xml"}),
        origin=host,
        max_bytes=2_000_000,
        timeout=8,
    )
    document = BeautifulSoup(raw, "html.parser")
    links = {}
    for node in document.select("a[href]"):
        if node.find_parent(["nav", "aside", "footer"]) or (
            node.find_parent("header") and not node.find_parent("article")
        ):
            continue
        try:
            url = canonical_url(urljoin(final, node["href"]))
        except ValueError:
            continue
        title = node.get_text(" ", strip=True) or str(node.get("aria-label") or "")
        if len(title) > len(links.get(url, "")) and urlsplit(url).netloc == host and url != final:
            links[url] = title[:1000]
    return links, raw


def original_for_hit(candidate, listing, links):
    if candidate.url in links:
        return candidate.url
    # Search providers often return only an opaque redirect. Accept a unique, complete official headline.
    # A weak keyword match on the same company's news page is insufficient.
    parts = re.split(r"\s[-–—|]\s", candidate.title, maxsplit=1)
    headline = " ".join(parts[0].casefold().split())
    if len(headline) < 30 or urlsplit(candidate.url).netloc == urlsplit(listing).netloc:
        return None
    matches = [url for url, title in links.items() if " ".join(title.casefold().split()) == headline]
    return matches[0] if len(matches) == 1 else None


def admit(
    db, candidate, member, *, publisher, listing, original, category, proof=None, plan=None, reopen=False
):
    listing, original = canonical_url(listing), canonical_url(original)
    if publisher_origin(listing) != publisher_origin(original) or original == listing:
        raise ImportFailure("公告栏目和原文须为同一发布机构官网的不同页面")
    links, raw = proof if proof is not None else listing_links(listing)
    if original not in links:
        raise ImportFailure("官网公告栏目中未找到该原文的直接链接，线索保留待核对")
    publisher = publisher.strip()
    if not publisher:
        raise ImportFailure("请填写已核实的发布机构")
    title = links[original]
    for attempt in range(2):
        try:
            with db.begin_nested():
                return _record_admission(
                    db, candidate, member, listing, original, publisher, category, title, raw, plan, reopen
                )
        except IntegrityError:
            if attempt:
                raise
            # Another source or reviewer may have recorded the same announcement.


def _record_admission(db, candidate, member, listing, original, publisher, category, title, raw, plan, reopen):
    key = collection.identity(original)
    item = db.scalar(select(CollectionItem).where(CollectionItem.identity_key == key).with_for_update())
    if item and item.status == "skipped" and (not reopen or item.import_id):
        raise ImportFailure(item.reason or "该公告已被采集规则跳过，请核对原因")
    if not item or item.status == "skipped":
        if not plan:
            # Keyed by the reviewed listing and topic; the same vendor may have separate newsrooms.
            name = (
                "已核实公告 · "
                + publisher[:140]
                + " · "
                + hashlib.sha256((listing + "|" + category).encode()).hexdigest()[:16]
            )
            plan = db.scalar(select(CollectionPlan).where(CollectionPlan.name == name))
            if not plan:
                config = collection.PlanConfig(
                    url=listing, adapter="discovery", category=category, publisher=publisher, nature="vendor"
                ).model_dump()
                plan = CollectionPlan(name=name, config=config, enabled=True, requested_by=member.id)
                db.add(plan)
                db.flush()
        if not plan.enabled or not collection.valid_owner(db, plan):
            raise ImportFailure("此官方公告来源已暂停或管理员已停用")
        path = settings.data_dir / "collections" / (hashlib.sha256(raw).hexdigest() + ".source")
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(raw)
        run = CollectionRun(
            plan_id=plan.id,
            config=plan.config,
            status="succeeded",
            discovered=1,
            raw_path=str(path.relative_to(settings.data_dir)),
            started_at=now(),
            finished_at=now(),
        )
        db.add(run)
        db.flush()
        if not item:
            item = CollectionItem(identity_key=key)
            db.add(item)
        # Preserve the identity while recording the verified source instead of the former listing filter.
        item.plan_id, item.run_id, item.config = plan.id, run.id, plan.config
        item.url, item.title, item.listed_date = original, title, None
        item.status, item.reason, item.updated_at = "discovered", None, now()
    elif not item.import_id:
        current_plan = db.get(CollectionPlan, item.plan_id)
        if not current_plan.enabled or not collection.valid_owner(db, current_plan):
            raise ImportFailure("此公告原有采集来源已暂停或管理员已停用")
        if item.status != "discovered":
            raise ImportFailure(item.reason or "此公告仍需在采集列表中核对")
    # The normal collector schedules imports and performs the same eligibility, quota and generation checks.
    candidate.status, candidate.original_url, candidate.import_id = "imported", original, item.import_id
    return item
