from collections import Counter
from datetime import timedelta

from sqlalchemy import func, select

from app import collection_worker, discovery, discovery_official, collection_selection as selection
from app.models import (
    CollectionBudget,
    CollectionItem,
    CollectionPlan,
    DiscoveryCandidate,
    DiscoverySearch,
    GenerationTask,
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


def test_direct_coverage_expiry_and_borrowed_slots():
    pool = [
        example("clinical", title="Time series in clinical care"),
        example("fresh"),
        example("waiting", age=16, waited=16),
        example("last-day", age=30),
        example("agent", "agent", "new vendor", "Device agent v2"),
        example("platform", "platform", "news", "Product update"),
    ]
    history = selection.History(publications=Counter({"platform": 5, "timeseries": 4}))
    chosen = [r.id for r in selection.ranked_candidates(pool, now(), history, limit=6)]
    assert chosen[0] == "agent"
    assert set(chosen[:3]) == {"agent", "last-day", "platform"}
    assert chosen.index("last-day") < chosen.index("waiting") < chosen.index("fresh")
    assert chosen[-1] == "clinical"
    assert list(selection.ranked_candidates([], now(), history, limit=6)) == []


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
