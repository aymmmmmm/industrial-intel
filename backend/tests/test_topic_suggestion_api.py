from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import topic_suggestion_api
from app.auth import hash_password
from app.main import app
from app.models import AuditEntry, DiscoverySearch, Member, TopicDiscoveryRun, TopicSuggestion, now
from conftest import sign_in

PATH = "/api/admin/topic-suggestions"


def suggest(db, **changes):
    at = now()
    run = db.scalar(select(TopicDiscoveryRun).where(TopicDiscoveryRun.day == at.date()))
    if run is None:
        run = TopicDiscoveryRun(
            day=at.date(),
            window_start=at - timedelta(days=7),
            window_end=at,
            status="succeeded",
            finished_at=at,
        )
        db.add(run)
        db.flush()
    fields = {
        "title": "工厂设备数据与工程软件联动",
        "reason": "多个发布方开始提供现场数据连接能力。",
        "query": "工业数据 工程软件",
        "category": "platform",
        "evidence": [
            {
                "title": "发布方公告",
                "url": "https://news.example.com/article",
                "original_url": "https://supplier.example.com/announcement",
                "original_status": "verified",
            }
        ],
        **changes,
    }
    item = TopicSuggestion(run_id=run.id, **fields)
    db.add(item)
    db.flush()
    db.commit()
    return item.id


def test_overview_requires_administrator_and_preserves_evidence(env):
    client, sessions, _ = env
    assert client.get(PATH).status_code == 401
    sign_in(client, "reader")
    assert client.get(PATH).status_code == 403
    client.post("/api/auth/logout")
    sign_in(client)
    assert client.get(PATH).json() == {"suggestions": [], "latest_run": None}
    with sessions() as db:
        item_id = suggest(db)
    overview = client.get(PATH).json()
    assert overview["latest_run"]["status"] == "succeeded"
    assert overview["latest_run"]["finished_at"]
    assert overview["suggestions"][0]["id"] == item_id
    assert overview["suggestions"][0]["evidence"][0]["original_status"] == "verified"


def test_confirmation_edits_query_and_schedules_search_once(admin):
    client, sessions, ids = admin
    with sessions() as db:
        item_id = suggest(db)
    endpoint = f"{PATH}/{item_id}/confirm"
    assert client.post(endpoint, json={"query": "  a  "}).status_code == 422
    assert (
        client.post(
            endpoint, json={"query": "工业数据 现场软件"}, headers={"x-csrf-token": "invalid"}
        ).status_code
        == 403
    )
    result = client.post(endpoint, json={"query": " 工业数据 现场软件 "})
    assert result.status_code == 200
    assert result.json()["status"] == "approved"
    assert client.post(endpoint, json={"query": "工业数据 现场软件"}).json() == result.json()
    assert client.post(endpoint, json={"query": "其他有效搜索"}).status_code == 409
    assert client.post(f"{PATH}/{item_id}/dismiss").status_code == 409
    with sessions() as db:
        search = db.scalars(select(DiscoverySearch)).one()
        assert search.id == result.json()["search_id"]
        assert (search.query, search.provider, search.category) == (
            "工业数据 现场软件",
            "google_news",
            "platform",
        )
        assert search.enabled and search.status == "queued" and search.next_check_at <= now()
        assert db.get(TopicSuggestion, item_id).query == search.query
        audit = db.scalars(select(AuditEntry).where(AuditEntry.action == "topic_suggestion.confirm")).one()
        assert audit.member_id == ids["admin"] and audit.details["search_id"] == search.id


@pytest.mark.parametrize(
    ("provider", "category", "enabled", "expected"),
    [
        ("google_news", "platform", True, 200),
        ("google_news", "platform", False, 409),
        ("bing", "platform", True, 409),
        ("google_news", "agent", True, 409),
    ],
)
def test_existing_search_must_match_and_be_enabled(admin, provider, category, enabled, expected):
    client, sessions, ids = admin
    query = "监测现场工业数据"
    with sessions() as db:
        item_id = suggest(db)
        search = DiscoverySearch(
            query=query, provider=provider, category=category, enabled=enabled, requested_by=ids["admin"]
        )
        db.add(search)
        db.commit()
        search_id = search.id
    response = client.post(f"{PATH}/{item_id}/confirm", json={"query": query})
    assert response.status_code == expected
    with sessions() as db:
        assert db.scalars(select(DiscoverySearch)).one().id == search_id
        item = db.get(TopicSuggestion, item_id)
        if response.is_success:
            assert item.status == "approved" and item.search_id == search_id
        else:
            assert item.status == "pending" and item.search_id is None and item.query != query


def test_dismissal_is_idempotent_and_cannot_create_search(admin):
    client, sessions, _ = admin
    with sessions() as db:
        item_id = suggest(db)
    endpoint = f"{PATH}/{item_id}/dismiss"
    assert client.post(endpoint).json() == {"status": "dismissed", "search_id": None}
    assert client.post(endpoint).json() == {"status": "dismissed", "search_id": None}
    assert client.post(f"{PATH}/{item_id}/confirm", json={"query": "监测现场工业数据"}).status_code == 409
    with sessions() as db:
        assert db.scalars(select(DiscoverySearch)).first() is None
        assert db.scalars(select(AuditEntry).where(AuditEntry.action == "topic_suggestion.dismiss")).one()


@pytest.mark.parametrize("same_suggestion", [True, False])
def test_parallel_confirmations_create_one_search(admin, monkeypatch, same_suggestion):
    first_client, sessions, _ = admin
    with sessions() as db:
        first_id = suggest(db)
        second_id = first_id if same_suggestion else suggest(db, title="生产现场数据的应用")
        db.add(
            Member(
                username="second-admin",
                display_name="第二位管理员",
                role="admin",
                password_hash=hash_password("test-password-123"),
            )
        )
        db.commit()

    barrier = Barrier(2, timeout=5)
    get_suggestion = topic_suggestion_api.get_suggestion

    def simultaneous_read(db, suggestion_id):
        item = get_suggestion(db, suggestion_id)
        barrier.wait()
        return item

    monkeypatch.setattr(topic_suggestion_api, "get_suggestion", simultaneous_read)
    with TestClient(app) as second_client, ThreadPoolExecutor(max_workers=2) as pool:
        sign_in(second_client, "second-admin")
        requests = [
            pool.submit(client.post, f"{PATH}/{item_id}/confirm", json={"query": "工业数据 现场软件"})
            for client, item_id in ((first_client, first_id), (second_client, second_id))
        ]
        responses = [request.result() for request in requests]
    assert all(response.status_code == 200 for response in responses)
    assert responses[0].json() == responses[1].json()
    with sessions() as db:
        assert db.scalars(select(DiscoverySearch)).one().id == responses[0].json()["search_id"]
        assert db.scalars(select(AuditEntry).where(AuditEntry.action == "discovery.create")).one()
        approvals = db.scalars(select(AuditEntry).where(AuditEntry.action == "topic_suggestion.confirm"))
        assert sorted(entry.target_id for entry in approvals) == sorted({first_id, second_id})
