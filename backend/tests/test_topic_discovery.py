from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app import topic_discovery
from app.codex_provider import GenerationFailure
from app.db import Base, make_engine
from app.models import DiscoverySearch, TopicDiscoveryRun, TopicSuggestion


def topic_database(monkeypatch):
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(topic_discovery, "SessionLocal", sessions)
    monkeypatch.setattr(topic_discovery.settings, "generation_enabled", True)
    return sessions


def test_daily_scan_creates_only_pending_suggestions(monkeypatch):
    sessions = topic_database(monkeypatch)
    cutoff = datetime(2026, 12, 7, 1, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(topic_discovery, "now", lambda: cutoff)
    material = {"id": "example"}
    windows = []

    def collect(_db, start, end):
        windows.append((start, end))
        return [material]

    def propose(materials, known, _directory):
        assert materials == [material]
        assert not known
        return [
            {
                "title": "现场仪表迁移",
                "reason": "可核对接入改造与停机时间。",
                "query": "现场仪表 迁移",
                "category": "platform",
                "evidence": [{
                    "title": "栏目发现的迁移资料",
                    "url": "https://example.com/news",
                    "original_url": None,
                    "original_status": "pending",
                }],
            }
        ]

    monkeypatch.setattr(topic_discovery, "collect_materials", collect)
    monkeypatch.setattr(topic_discovery, "propose_topics", propose)
    topic_discovery.scan_topics.run()
    topic_discovery.scan_topics.run()

    assert windows == [(cutoff - timedelta(days=7), cutoff)]
    with sessions() as db:
        run = db.scalars(select(TopicDiscoveryRun)).one()
        suggestion = db.scalars(select(TopicSuggestion)).one()
        assert run.status == "succeeded"
        assert suggestion.status == "pending"
        assert suggestion.search_id is None
        assert db.scalar(select(func.count()).select_from(DiscoverySearch)) == 0


def test_failed_scan_preserves_window_for_next_day(monkeypatch):
    sessions = topic_database(monkeypatch)
    cutoff = datetime(2026, 12, 7, 1, 5, tzinfo=timezone.utc)
    with sessions() as db:
        previous = cutoff - timedelta(days=1)
        db.add(TopicDiscoveryRun(
            day=previous.date(),
            window_start=previous - timedelta(days=1),
            window_end=previous,
            status="succeeded",
        ))
        db.commit()
    windows = []

    def collect(_db, start, end):
        windows.append((start, end))
        return [{"id": "example"}]

    def propose(*_args):
        if len(windows) == 1:
            raise GenerationFailure("test", "主题建议暂不可用")
        return []

    monkeypatch.setattr(topic_discovery, "now", lambda: cutoff)
    monkeypatch.setattr(topic_discovery, "collect_materials", collect)
    monkeypatch.setattr(topic_discovery, "propose_topics", propose)
    topic_discovery.scan_topics.run()
    topic_discovery.scan_topics.run()
    tomorrow = cutoff + timedelta(days=1)
    monkeypatch.setattr(topic_discovery, "now", lambda: tomorrow)
    topic_discovery.scan_topics.run()

    assert windows == [(previous, cutoff), (previous, tomorrow)]
    with sessions() as db:
        runs = db.scalars(select(TopicDiscoveryRun).order_by(TopicDiscoveryRun.day)).all()
        assert [run.status for run in runs] == ["succeeded", "failed", "succeeded"]
        assert runs[1].error == "主题建议暂不可用"
