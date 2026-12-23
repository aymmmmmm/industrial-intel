"""日期识别、放假安排、周报恢复、通知过期、线索关闭、原文核对和内容监控。"""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import (
    digest_worker as dw,
    digests as d,
    discovery,
    notifications as n,
    operations_checks as checks,
    source_updates,
    worker,
)
from app.codex_provider import GenerationFailure
from app.config import settings
from app.extraction import ImportFailure, TransientImportFailure, parse_document
from app.models import (
    AuditEntry,
    DigestIssue,
    DigestSchedule,
    DigestTask,
    DiscoveryCandidate,
    DiscoverySearch,
    now,
)
from app.workdays import calendar_missing, is_workday
from test_digests import create, execute, published  # noqa: F401

PAGE = """<html><head><title>T</title>
<script type="application/ld+json">{"@type":"NewsArticle","datePublished":"2026-12-01"}</script></head>
<body>%s<main><article>%s<h1>T</h1><p>This paragraph is long enough to be the article body.</p></article></main>
</body></html>"""
CARD = '<a href="/x"><time datetime="2026-10-05">Oct 5</time></a>'


@pytest.mark.parametrize(
    "before,header,expected",
    [
        (f"<aside>{CARD}</aside>", "", "2026-12-01"),
        (CARD, "", "2026-12-01"),
        # 页面标出的日期与结构化数据不同时，以读者看到的日期为准。
        (CARD, '<time datetime="2026-11-10">Nov 10</time>', "2026-11-10"),
    ],
)
def test_related_article_dates_do_not_replace_the_publication_date(before, header, expected):
    page = parse_document((PAGE % (before, header)).encode(), "text/html", final_url="https://example.com/a")
    assert str(page["published_date"]) == expected


def test_holidays_and_working_weekends():
    assert not is_workday(date(2027, 1, 1)) and is_workday(date(2027, 1, 31))
    assert not is_workday(date(2027, 2, 8)) and is_workday(date(2026, 12, 22))
    config = d.ScheduleConfig()
    before = datetime(2027, 2, 4, 12, tzinfo=timezone.utc)
    assert d.next_cutoff(before, "daily", config).astimezone(d.TZ).date() == date(2027, 2, 14)
    assert calendar_missing(date(2027, 11, 1)) is None and calendar_missing(date(2027, 12, 20)) == 2028


def test_daily_schedule_on_a_holiday_moves_to_the_next_workday(published, monkeypatch):  # noqa: F811
    client, sessions, _, _, _ = published
    client.put("/api/admin/digests/schedule", json={"enabled": True, "config": {}}).raise_for_status()
    holiday = datetime(2027, 1, 1, 8, 30, tzinfo=d.TZ)
    for module in (d, dw):
        monkeypatch.setattr(module, "now", lambda: holiday + timedelta(minutes=1))
    with sessions() as db:
        schedule = db.get(DigestSchedule, "team")
        schedule.next_daily, schedule.next_weekly = holiday, holiday + timedelta(days=7)
        db.commit()
    dw.digest_tick.run()
    with sessions() as db:
        schedule = db.get(DigestSchedule, "team")
        assert schedule.last_error is None and not db.scalar(select(DigestIssue))
        assert schedule.next_daily.astimezone(d.TZ).date() == date(2027, 1, 4)


def test_only_the_latest_missed_weekly_is_created(published):  # noqa: F811
    client, sessions, _, _, _ = published
    client.put("/api/admin/digests/schedule", json={"enabled": True, "config": {}}).raise_for_status()
    latest = d.latest_cutoff(now(), "weekly", d.ScheduleConfig())
    with sessions() as db:
        schedule = db.get(DigestSchedule, "team")
        schedule.next_weekly = latest - timedelta(days=21)
        schedule.next_daily = now() + timedelta(days=1)
        db.commit()
    dw.digest_tick.run()
    dw.digest_tick.run()
    with sessions() as db:
        issues = db.scalars(select(DigestIssue).where(DigestIssue.kind == "weekly")).all()
        assert [d.utc(issue.window_end) for issue in issues] == [d.utc(latest)]
        assert db.get(DigestSchedule, "team").next_weekly > now()


@pytest.fixture
def failed_weekly(published):  # noqa: F811
    _, sessions, _, _, _ = published
    day = d.latest_cutoff(now(), "weekly", d.ScheduleConfig()).date().isoformat()
    issue = create(published, "weekly", day)

    def fail(**fields):
        with sessions() as db:
            task = db.get(DigestTask, issue["task"]["id"])
            values = {"status": "failed", "attempts": 1, "automatic": True, "error_code": "invalid_json"}
            for key, value in {**values, "finished_at": now() - timedelta(minutes=11), **fields}.items():
                setattr(task, key, value)
            db.get(DigestIssue, issue["id"]).status = "draft"
            db.commit()

    def status(at=None):
        with sessions() as db:
            dw.retry_weekly(db, at or now())
            db.commit()
            return db.get(DigestTask, issue["task"]["id"]).status

    return fail, status, issue


def test_failed_weekly_is_retried_once_within_its_week(failed_weekly, monkeypatch):
    fail, status, _ = failed_weekly
    fail(finished_at=now() - timedelta(minutes=5))
    assert status() == "failed"
    fail()
    assert status() == "queued"
    fail(attempts=2)
    assert status() == "failed"
    fail(error_code="source_unavailable")
    assert status() == "failed"
    fail()
    assert status(now() + timedelta(days=8)) == "failed"
    # 任务使用的模型服务已更换时，不再调用原来的服务。
    monkeypatch.setattr(settings, "generation_provider", "deepseek")
    assert status() == "failed"


def test_weekly_waits_for_the_model_account_to_recover(failed_weekly):
    fail, status, _ = failed_weekly
    fail(error_code="insufficient_balance", attempts=2)
    assert status() == "failed"
    fail(error_code="insufficient_balance", attempts=2, finished_at=now() - timedelta(hours=7))
    assert status() == "queued"


def test_old_weekly_notification_expires_by_period():
    class Item:
        kind, created_at = "weekly", now()

    class Issue:
        window_end = now() - timedelta(days=18)

    assert n.expired(Item, Issue, now())
    Issue.window_end = now() - timedelta(days=2)
    assert not n.expired(Item, Issue, now())


@pytest.mark.parametrize(
    "kind,edition,title",
    [
        ("daily", "scheduled", "12月7日工业情报日报"),
        ("daily", "interim", "12月7日工业情报阶段摘要"),
        ("weekly", "scheduled", "11月30日—12月7日工业情报周报"),
    ],
)
def test_message_titles_fit_the_wechat_field(kind, edition, title):
    end = datetime(2026, 12, 7, 8, 30, tzinfo=d.TZ)
    issue = DigestIssue(kind=kind, edition=edition, window_start=end - timedelta(days=7), window_end=end)
    assert n.digest_message_title(issue) == title and len(title) <= 20


def test_unverified_leads_close_after_thirty_days(admin):
    _, sessions, ids = admin
    with sessions() as db:
        search = DiscoverySearch(query="industrial ai", category="agent", requested_by=ids["admin"])
        db.add(search)
        db.flush()
        for age in (31, 5):
            db.add(
                DiscoveryCandidate(
                    search_id=search.id,
                    identity_key=str(age),
                    url=f"https://e.example/{age}",
                    title="T",
                    created_at=now() - timedelta(days=age),
                )
            )
        db.commit()
        assert discovery.close_expired(db, now()) == 1
        db.commit()
        rows = {c.identity_key: c.status for c in db.scalars(select(DiscoveryCandidate))}
        assert rows == {"31": "dismissed", "5": "pending"}
        assert "系统自动关闭" in db.scalar(select(AuditEntry)).details["note"]


def test_source_change_detection(monkeypatch):
    body = b"<html><body><article><p>Accuracy reached 81 percent in the  field test.</p></article></body></html>"
    monkeypatch.setattr(source_updates, "download", lambda url: (body, "text/html", url))
    url = "https://vendor.example/a"
    assert source_updates.source_change(url, ["Accuracy reached 81 percent in the field test."]) is None
    assert "1 处在原文中找不到" in source_updates.source_change(url, ["Accuracy reached 91 percent."])

    def missing(_url):
        raise ImportFailure("来源返回 HTTP 404")

    monkeypatch.setattr(source_updates, "download", missing)
    assert "HTTP 404" in source_updates.source_change(url, ["x"])
    abstract = b'<meta name="citation_pdf_url" content="https://arxiv.org/pdf/2611.12345v3">'
    monkeypatch.setattr(source_updates, "download", lambda url: (abstract, "text/html", url))
    assert "v3" in source_updates.source_change("https://arxiv.org/html/2611.12345v1", ["x"])
    assert source_updates.source_change("https://arxiv.org/abs/2611.12345v3", ["x"]) is None


def test_source_checks_are_spaced_and_reported(published, monkeypatch):  # noqa: F811
    _, sessions, _, article_id, _ = published
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    results = iter([TransientImportFailure("公共 DNS 查询失败"), "原文已变化"])
    calls = []

    def change(url, _quotes):
        calls.append(url)
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(source_updates, "source_change", change)
    start = now()
    # 首次核对遇到网络故障，一天后重试；核对完成后七天内不再访问。
    for hours, count in ((0, 1), (1, 1), (25, 2), (72, 2)):
        at = start + timedelta(hours=hours)
        monkeypatch.setattr(source_updates, "now", lambda at=at: at)
        source_updates.tick.run()
        with sessions() as db:
            for entry in db.scalars(select(AuditEntry).where(AuditEntry.action == source_updates.ACTION)):
                if d.utc(entry.created_at) < start + timedelta(minutes=1) and count == 2 and len(calls) == 2:
                    entry.created_at = start
            db.commit()
        assert len(calls) == count
    with sessions() as db:
        assert checks.source_check(db, start)["status"] == "warning"


def test_content_checks_report_empty_dailies_and_overdue_weekly(published):  # noqa: F811
    client, sessions, _, _, _ = published
    client.put("/api/admin/digests/schedule", json={"enabled": True, "config": {}}).raise_for_status()
    at = now()
    with sessions() as db:
        assert checks.supply_check(db)["status"] == "ok"
        for days, status in ((5, "published"), (4, "empty"), (3, "empty"), (2, "draft")):
            end = at - timedelta(days=days)
            db.add(
                DigestIssue(
                    kind="daily",
                    edition="scheduled",
                    status=status,
                    window_start=end - timedelta(days=1),
                    window_end=end,
                )
            )
        db.get(DigestSchedule, "team").next_weekly = at - timedelta(days=11)
        db.commit()
        result = {check["key"]: check for check in checks.content_checks(db, at)}
        assert result["content_supply"]["status"] == "critical" and "连续 3 期" in result["content_supply"]["detail"]
        assert result["weekly_supply"]["status"] == "critical"


def test_internal_model_uses_strict_schema_without_a_key(tmp_path, monkeypatch):
    import json

    import httpx

    from app import deepseek_provider
    from app.model_provider import run_model

    (tmp_path / "prompt.txt").write_text("原文")
    (tmp_path / "schema.json").write_text('{"type":"object"}')
    with pytest.raises(GenerationFailure) as failure:
        run_model(tmp_path, "internal", "", "low")
    assert failure.value.code == "missing_internal_model"
    seen = []

    def handler(request):
        seen.append(request)
        message = {"content": '{"ok": true}', "reasoning": "内部过程"}
        choice = {"message": message, "finish_reason": "stop"}
        return httpx.Response(200, json={"model": "m", "choices": [choice], "usage": {"total_tokens": 5}})

    client, timeouts = httpx.AsyncClient, []

    def connect(timeout, **_):
        timeouts.append(timeout.read)
        return client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(settings, "internal_model_url", "http://model.internal/v1/chat/completions")
    monkeypatch.setattr(deepseek_provider.httpx, "AsyncClient", connect)
    assert run_model(tmp_path, "internal", "m", "low") == ({"ok": True}, {"total_tokens": 5})
    assert timeouts == [settings.internal_model_timeout_seconds]
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == settings.internal_model_url and "authorization" not in seen[0].headers
    assert body["response_format"]["json_schema"]["strict"] and body["reasoning_effort"] == "low"
    assert body["max_tokens"] == settings.paper_output_tokens
    execution = json.loads((tmp_path / "execution.json").read_text())
    assert execution["provider"] == "internal" and "内部过程" not in json.dumps(execution, ensure_ascii=False)
