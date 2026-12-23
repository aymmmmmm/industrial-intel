from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app import collection_worker, discovery, discovery_official, collection_selection as selection
from app.models import (
    CollectionBudget,
    CollectionItem,
    CollectionPlan,
    DiscoveryCandidate,
    DiscoverySearch,
    DocumentVersion,
    GenerationTask,
    ImportTask,
    now,
)
from test_collection import discover, import_items, pipeline  # noqa: F401


def example(
    id_, category="timeseries", publisher="journal", title="Time series forecasting", age=0, waited=0
):
    at = now()
    return selection.Candidate(
        id_,
        title,
        "https://source.example/" + id_,
        at.astimezone(selection.BEIJING).date() - timedelta(days=age),
        at - timedelta(days=waited),
        category,
        publisher,
        30,
    )


def test_direct_coverage_freshness_and_borrowed_slots():
    pool = [
        example("clinical", title="Time series in clinical care"),
        example("fresh"),
        example("at-cutoff", age=7),
        example("expired", age=8),
        example("agent", "agent", "new vendor", "Device agent v2"),
        example("platform", "platform", "news", "Product update"),
    ]
    history = selection.History(publications=Counter({"platform": 5, "timeseries": 4}))
    chosen = [r.id for r in selection.ranked_candidates(pool, now(), history, limit=6)]
    assert chosen[0] == "agent"
    assert set(chosen[:3]) == {"agent", "fresh", "platform"}
    assert chosen.index("fresh") < chosen.index("at-cutoff")
    assert "expired" not in chosen
    assert chosen[-1] == "clinical"
    assert list(selection.ranked_candidates([], now(), history, limit=6)) == []


@pytest.mark.parametrize("alternate_source", [False, True])
def test_reconcile_releases_last_slot(pipeline, monkeypatch, alternate_source):  # noqa: F811
    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch, ("a", "b", "c", "d"))
    collection_worker.reconcile()
    import_items(pipeline, monkeypatch, unique=True)
    day = now().astimezone(selection.BEIJING).date()
    midnight = datetime.combine(day, datetime.min.time(), selection.BEIJING)
    with sessions() as db:
        items = db.scalars(select(CollectionItem).order_by(CollectionItem.title)).all()
        for item in items:
            item.created_at = midnight - timedelta(days=1)
            item.listed_date = None
        older = db.get(DocumentVersion, db.get(ImportTask, items[-1].import_id).version_id)
        older.published_date = day - timedelta(days=8)
        late_import = db.get(ImportTask, items[-2].import_id)
        late_import.status = "processing"
        late_id = late_import.id
        db.commit()
    at = midnight + timedelta(minutes=1)
    monkeypatch.setattr(collection_worker, "now", lambda: at)
    monkeypatch.setattr(selection.collection, "now", lambda: at)
    monkeypatch.setattr("app.config.settings.collection_daily_generation_limit", 2)
    collection_worker.reconcile()
    with sessions() as db:
        assert db.get(CollectionBudget, day).reserved == 1
        states = {item.status: item.reason for item in db.scalars(select(CollectionItem))}
        assert "04:00" in states["budget_wait"]
        assert "7 天范围" in states["ready"]
        db.scalar(select(GenerationTask)).created_at = at
        if alternate_source:
            db.get(ImportTask, late_id).status = "succeeded"
            late_candidate = db.scalar(select(CollectionItem).where(CollectionItem.import_id == late_id))
            late_candidate.config = {**late_candidate.config, "publisher": "正式机构", "category": "agent"}
        db.commit()
    at = midnight + timedelta(hours=2, minutes=35) if alternate_source else midnight + timedelta(hours=4)
    collection_worker.reconcile()
    with sessions() as db:
        assert db.get(CollectionBudget, day).reserved == 2
        drafts = db.scalars(select(CollectionItem).where(CollectionItem.status == "generating")).all()
        assert len(drafts) == 2
        assert any(item.import_id == late_id for item in drafts) == alternate_source
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 2


def test_parallel_arxiv_links_spend_only_one_slot(pipeline, monkeypatch):  # noqa: F811
    from app.models import DocumentVersion, ImportTask

    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch, ("a", "b"))
    import_items(pipeline, monkeypatch, unique=True)
    with sessions() as db:
        for idx, item in enumerate(db.scalars(select(CollectionItem)), start=1):
            v = db.get(DocumentVersion, db.get(ImportTask, item.import_id).version_id)
            v.final_url = f"https://arxiv.org/abs/2611.12345v{idx}"
            v.parser_version = "arxiv-fulltext-v1"
        db.commit()
    collection_worker.reconcile()
    collection_worker.reconcile()
    with sessions() as db:
        rows = db.scalars(select(CollectionItem)).all()
        assert sorted(i.status for i in rows) == ["duplicate", "generating"]
        assert next(i for i in rows if i.status == "duplicate").duplicate_of == next(
            i.id for i in rows if i.status == "generating"
        )
        assert db.scalar(select(CollectionBudget.reserved)) == 1


def test_reviewed_official_listing_reenters_shared_selection(pipeline, monkeypatch):  # noqa: F811
    client, sessions, _, _ = pipeline
    monkeypatch.setattr(discovery, "SessionLocal", sessions)
    source = "https://vendor.example/official-news"
    hit = "https://vendor.example/products/new-v1"
    raw = b'<a href="/products/new-v1">Industrial analysis v1</a><a href="/products/new-v2">Industrial analysis v2</a>'
    monkeypatch.setattr(discovery_official, "download", lambda *a, **k: (raw, "text/html", source))
    results = [{"url": hit, "title": "Industrial analysis v1"}]
    monkeypatch.setattr(discovery, "search_results", lambda *a: results)
    search = client.post(
        "/api/admin/discovery/searches", json={"query": "industrial release", "category": "analytics"}
    ).json()["id"]
    discovery.run(search)
    c = client.get("/api/admin/discovery").json()["candidates"][0]
    review = "/api/admin/discovery/candidates/" + c["id"] + "/review"
    data = {
        "action": "admit_official",
        "publisher": "Example vendor",
        "official_listing": source,
        "original_url": hit,
    }
    assert (
        client.post(review, json={**data, "original_url": "https://vendor.example/unverified"}).status_code
        == 422
    )
    assert (
        client.post(review, json={**data, "official_listing": "https://news.google.com/rss"}).status_code
        == 422
    )
    assert client.post(review, json=data).status_code == 200
    assert client.post(review, json=data).status_code == 200
    admitted = client.get("/api/admin/discovery?status=imported").json()["candidates"][0]
    assert admitted["import_id"] is None
    assert admitted["import_status"] is None
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(CollectionItem)) == 1
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 0
        s = db.get(DiscoverySearch, search)
        s.next_check_at = now() - timedelta(seconds=2)
        db.commit()
    results[:] = [
        {"url": "https://vendor.example/products/new-v2", "title": "New v2"},
        {"url": "https://vendor.example/unknown", "title": "Unknown product"},
        {"url": "https://news.google.com/rss/opaque", "title": "New v2"},
    ]
    discovery.run(search)
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(CollectionItem)) == 2
        assert (
            db.scalar(
                select(func.count())
                .select_from(DiscoveryCandidate)
                .where(DiscoveryCandidate.status == "pending")
            )
            == 2
        )
        plan = next(p for p in db.scalars(select(CollectionPlan)) if p.config["adapter"] == "discovery")
        assert client.post(f"/api/admin/collection/plans/{plan.id}/check").status_code == 409
    collection_worker.reconcile()
    import_items(pipeline, monkeypatch, unique=True)
    collection_worker.reconcile()
    with sessions() as db:
        assert set(db.scalars(select(CollectionItem.status))) == {"generating"}
        assert db.scalar(select(CollectionBudget.reserved)) == 2
        assert all(
            c.import_id
            for c in db.scalars(select(DiscoveryCandidate).where(DiscoveryCandidate.status == "imported"))
        )


def test_manual_approval_revives_keyword_filtered_article_once(pipeline, monkeypatch):  # noqa: F811
    client, sessions, _, plan_id = pipeline
    listing = "https://source.example/news"
    original_url = "https://source.example/posts/release"
    raw = b'<article><a href="/posts/release">Industrial analytics product release</a></article>'
    monkeypatch.setattr(collection_worker, "download", lambda *args, **kwargs: (raw, "text/html", listing))
    monkeypatch.setattr(discovery_official, "download", lambda *args, **kwargs: (raw, "text/html", listing))
    monkeypatch.setattr(discovery, "SessionLocal", sessions)
    monkeypatch.setattr(
        discovery, "search_results", lambda *args: [{"url": original_url, "title": "Product release"}]
    )
    with sessions() as db:
        plan = db.get(CollectionPlan, plan_id)
        plan.config = {**plan.config, "keywords": ["vibration"]}
        db.commit()
    run = client.post(f"/api/admin/collection/plans/{plan_id}/check").json()
    collection_worker.collect_source.run(run["id"])
    with sessions() as db:
        item = db.scalar(select(CollectionItem))
        assert item.status == "skipped"
        item_id = item.id
    search_id = client.post(
        "/api/admin/discovery/searches", json={"query": "industrial release", "category": "analytics"}
    ).json()["id"]
    discovery.run(search_id)
    candidate_id = client.get("/api/admin/discovery").json()["candidates"][0]["id"]
    review = f"/api/admin/discovery/candidates/{candidate_id}/review"
    data = {"action": "admit_official", "publisher": "Example vendor", "official_listing": listing}
    assert client.post(review, json={**data, "original_url": listing + "/wrong"}).status_code == 422
    with sessions() as db:
        assert db.get(CollectionItem, item_id).status == "skipped"
        assert db.get(DiscoveryCandidate, candidate_id).status == "pending"
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 0
    assert client.post(review, json={**data, "original_url": original_url}).status_code == 200
    with sessions() as db:
        assert db.get(CollectionItem, item_id).status == "discovered"
        assert db.get(CollectionItem, item_id).config["category"] == "analytics"
        assert db.scalar(select(func.count()).select_from(CollectionItem)) == 1
    collection_worker.reconcile()
    collection_worker.reconcile()
    candidate = client.get("/api/admin/discovery?status=imported").json()["candidates"][0]
    assert candidate["import_status"] == "queued"
    import_id = candidate["import_id"]
    assert import_id
    assert client.post(review, json={**data, "original_url": original_url}).json()["import_id"] == import_id
    import_items(pipeline, monkeypatch)
    collection_worker.reconcile()
    candidate = client.get("/api/admin/discovery?status=imported").json()["candidates"][0]
    assert candidate["import_status"] == "succeeded"
    with sessions() as db:
        assert db.get(CollectionItem, item_id).import_id == import_id
        assert db.scalar(select(func.count()).select_from(ImportTask)) == 1


def test_concurrent_reviews_share_the_same_collection_item(pipeline, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    client, sessions, ids, _ = pipeline
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")
    listing = "https://vendor.example/news"
    original = "https://vendor.example/posts/release"
    ready = Barrier(2)

    def listing_links(verified_listing):
        assert verified_listing == listing
        ready.wait(timeout=5)
        return {original: "Industrial analytics release"}, b"official collection listing"

    monkeypatch.setattr(discovery_official, "listing_links", listing_links)
    search_id = client.post(
        "/api/admin/discovery/searches", json={"query": "industrial release", "category": "analytics"}
    ).json()["id"]
    with sessions() as db:
        candidates = [
            DiscoveryCandidate(
                search_id=search_id,
                identity_key=f"search-hit-{idx}",
                title="Industrial analytics release",
                url=f"https://vendor.example/search-result-{idx}",
            )
            for idx in range(2)
        ]
        db.add_all(candidates)
        db.commit()
        candidate_ids = [candidate.id for candidate in candidates]
        member_id = ids["admin"]

    def review_candidate(candidate_id):
        from app.models import Member

        with sessions() as db:
            return discovery.review(
                candidate_id,
                discovery.Review(
                    action="admit_official",
                    publisher="Example vendor",
                    official_listing=listing,
                    original_url=original,
                ),
                db.get(Member, member_id),
                db,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(review_candidate, candidate_id) for candidate_id in candidate_ids]
        assert [future.result(timeout=10)["status"] for future in futures] == ["imported", "imported"]
    collection_worker.reconcile()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(CollectionItem)) == 1
        task_id = db.scalars(select(ImportTask.id)).one()
        assert list(db.scalars(select(DiscoveryCandidate.import_id))) == [task_id, task_id]


def test_two_urls_for_the_same_dated_release_require_matching_original_and_listing():
    from dataclasses import replace

    title = "Example releases industrial analytics application version 2.0"
    a = replace(example("one", "analytics", "Example", title), listed_title=title)
    b = replace(a, id="two", url="https://source.example/releases/translated")
    generic = replace(a, id="three", url="https://source.example/unrelated", listed_title="Another item")
    history = selection.History()
    assert len(list(selection.ranked_candidates([a, b, generic], now(), history))) == 2


def test_opaque_search_result_matches_unique_full_headline_only():
    from types import SimpleNamespace

    source = "https://new.example/news"
    url = source + "/release"
    title = "Example launches its new industrial analytics platform"
    hit = SimpleNamespace(title=title + " - Example", url="https://news.google.com/rss/opaque")
    assert discovery_official.original_for_hit(hit, source, {url: title}) == url
    assert discovery_official.original_for_hit(hit, source, {url: title, url + "2": title}) is None
    assert discovery_official.original_for_hit(hit, source, {url: "Example launches a model"}) is None


def test_configured_cases_compete_equally_and_morning_fallback_stays_last():
    paper = example("paper", title="Industrial time series forecasting")
    case = example("case", "application", "UptimeAI", "Kiln optimization case")
    fallback = replace(case, id="fallback", url=case.url + "-2", morning_fallback=True)
    assert case.relevance == "direct" and fallback.relevance == "adjacent"
    picks = selection.ranked_candidates([fallback, paper, case], now(), selection.History())
    assert [pick.id for pick in picks][-1] == "fallback"
