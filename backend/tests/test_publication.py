from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from app import publication as p
from app.generation import MORNING_FALLBACK_LABEL
from app.models import Article, ArticleVersion, PublicationPolicy, PublicationReview
from conftest import full_content

TZ = ZoneInfo("Asia/Shanghai")
AT = datetime(2026, 11, 10, 8, 0, tzinfo=TZ)


def create(client, evidence, slug, *, relevance="direct", age=1, approve=True, fallback=False):
    c = full_content(evidence)
    c["source_date"] = (AT.date() - timedelta(days=age)).isoformat()
    c["title"] = slug
    if fallback:
        c["basis"] = MORNING_FALLBACK_LABEL + c["basis"]
    response = client.post(
        "/api/admin/articles", json={"event_key": "https://source.example/" + slug, "content": c}
    )
    assert response.status_code == 201, response.text
    a = response.json()
    if approve:
        response = client.put(
            "/api/admin/publication/reviews/" + a["id"],
            json={
                "expected_revision": a["revision"],
                "version": a["version"],
                "decision": "approved",
                "relevance": relevance,
                "note": "已对照原文逐项核对事实、实验条件和行业结论",
                "evidence_reviewed": True,
            },
        )
        assert response.status_code == 200, response.text
    return a


def setup(parsed):
    client, sessions, ids, document, evidence = parsed
    assert client.put("/api/admin/publication/enabled", json={"enabled": True}).status_code == 200
    return client, sessions, evidence["id"]


def test_priority_limit_weekend_and_idempotence(parsed):
    client, sessions, evidence = setup(parsed)
    adjacent = create(client, evidence, "adjacent-new", relevance="adjacent", age=0)
    direct = [create(client, evidence, f"direct-{i}", age=i + 1) for i in range(4)]
    create(client, evidence, "not-reviewed", approve=False)
    with sessions() as db:
        assert not p.execute(db, AT.replace(day=14), manual=True)["published"]
        assert not p.execute(db, AT.replace(hour=7))["published"]
        assert not p.execute(db, AT.replace(hour=20))["published"]
        assert p.execute(db, AT)["published"] == [a["id"] for a in direct[:3]]
        db.commit()
        assert not p.execute(db, AT)["published"]
        assert p.execute(db, AT + timedelta(days=1))["published"] == [direct[3]["id"], adjacent["id"]]
        db.commit()
        assert p.published_count(db, AT.date()) == 3


def test_newer_morning_fallback_does_not_displace_direct_articles(parsed):
    client, sessions, evidence = setup(parsed)
    fallback = create(client, evidence, "morning-fallback", age=0, fallback=True)
    direct = [create(client, evidence, f"direct-{i}", age=i + 1) for i in range(3)]
    with sessions() as db:
        assert p.execute(db, AT)["published"] == [article["id"] for article in direct]
        assert db.get(Article, fallback["id"]).status == "draft"


def test_explicit_schedule_can_publish_fallback_in_reserved_last_slot(parsed):
    client, sessions, evidence = setup(parsed)
    direct = [create(client, evidence, f"ordinary-{i}") for i in range(2)]
    fallback = create(client, evidence, "morning-fallback", fallback=True)
    with sessions() as db:
        assert p.execute(db, AT)["published"] == [article["id"] for article in direct]
        assert p.execute(db, AT)["published"] == []
        assert p.execute(db, AT, manual=True)["published"] == [fallback["id"]]
        db.commit()


def test_changed_version_disabled_owner_stale_and_manual_count(parsed):
    client, sessions, evidence = setup(parsed)
    changed = create(client, evidence, "changed")
    inactive = create(client, evidence, "inactive")
    stale = create(client, evidence, "stale", age=31)
    future = create(client, evidence, "future", age=-1)
    eligible = [create(client, evidence, f"ok-{i}") for i in range(3)]
    with sessions() as db:
        a = db.get(Article, changed["id"])
        old = p.latest_version(db, a)
        db.add(
            ArticleVersion(
                article_id=a.id, number=old.number + 1, content=old.content, author_id=old.author_id
            )
        )
        # A demoted reviewer cannot authorize an automatic publication.
        review = db.get(PublicationReview, inactive["id"])
        from app.models import Member

        member = Member(
            username="former", display_name="Former", password_hash="unused", role="member", active=True
        )
        db.add(member)
        db.flush()
        review.reviewed_by = member.id
        a = db.get(Article, eligible[0]["id"])
        p.publish_version(db, a, p.latest_version(db, a), db.get(Member, old.author_id), AT)
        db.commit()
        assert len(p.execute(db, AT)["published"]) == 2
        db.commit()
        for a in [changed, inactive, stale, future]:
            assert db.get(Article, a["id"]).status == "draft"
        db.get(PublicationPolicy, "team").enabled = False
        db.commit()
        assert not p.execute(db, AT + timedelta(days=1), manual=True)["published"]


def test_review_requires_ack_and_preview_respects_weekdays(parsed, monkeypatch):
    client, sessions, evidence = setup(parsed)
    a = create(client, evidence, "pending", approve=False)
    data = dict(
        expected_revision=a["revision"],
        version=a["version"],
        decision="approved",
        relevance="direct",
        note="审核记录必须绑定文章当前版本并核对原文",
    )
    assert client.put("/api/admin/publication/reviews/" + a["id"], json=data).status_code == 422
    data["evidence_reviewed"] = True
    assert client.put("/api/admin/publication/reviews/" + a["id"], json=data).status_code == 200
    monkeypatch.setattr(p, "now", lambda: AT.replace(day=13, hour=20))
    state = client.get("/api/admin/publication").json()
    assert state["items"][0]["planned_date"] == "2026-11-16"
    data["decision"] = "hold"
    assert client.put("/api/admin/publication/reviews/" + a["id"], json=data).status_code == 200
    assert client.get("/api/admin/publication").json()["items"][0]["planned_date"] is None


def test_postgres_concurrent_runs_keep_daily_limit(parsed):
    import pytest
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    client, sessions, evidence = setup(parsed)
    with sessions() as db:
        if db.bind.dialect.name != "postgresql":
            pytest.skip("Requires PostgreSQL row locking")
    for i in range(6):
        create(client, evidence, f"concurrent-{i}")
    barrier = Barrier(2)

    def run():
        with sessions() as db:
            barrier.wait(timeout=10)
            result = p.execute(db, AT)
            db.commit()
            return result["published"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert sum(map(len, results)) == 3
    with sessions() as db:
        assert p.published_count(db, AT.date()) == 3
