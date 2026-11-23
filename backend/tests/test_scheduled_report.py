"""The scheduled-run report must not confuse manual work with automatic execution."""

import importlib.util
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from app.models import DigestIssue, DigestTask, AuditEntry

spec = importlib.util.spec_from_file_location(
    "scheduled_report", Path(__file__).resolve().parents[2] / "scripts/check_publication_digest.py"
)
report_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report_module)


def test_report_waits_for_cutoff_and_requires_real_publication(env, monkeypatch):
    _, sessions, ids = env
    day = date(2026, 11, 11)
    tz = ZoneInfo("Asia/Shanghai")
    monkeypatch.setattr(report_module, "now", lambda: datetime(2026, 11, 11, 8, 0, tzinfo=tz))
    with sessions() as db:
        assert report_module.report(db, day)["status"] == "pending"
        monkeypatch.setattr(report_module, "now", lambda: datetime(2026, 11, 11, 8, 45, tzinfo=tz))
        assert report_module.report(db, day)["status"] == "missing"
        issue = DigestIssue(
            kind="daily",
            edition="scheduled",
            window_start=datetime(2026, 11, 10, 8, 30, tzinfo=tz),
            window_end=datetime(2026, 11, 11, 8, 30, tzinfo=tz),
            status="draft",
        )
        db.add(issue)
        db.flush()
        task = DigestTask(
            issue_id=issue.id,
            requested_by=ids["admin"],
            automatic=True,
            status="succeeded",
            source_snapshot={"articles": []},
            source_hash="0" * 64,
            prompt_hash="0" * 64,
            prompt_version="test",
            prompt="test",
            output_schema={},
            model="test",
            reasoning_effort="low",
        )
        db.add(task)
        db.commit()
        monkeypatch.setattr(
            report_module.digests, "select_snapshot", lambda *a: {"articles": [], "excluded": []}
        )
        result = report_module.report(db, day)
        assert result["status"] == "needs_review" and not result["publication_verified"]
        event = AuditEntry(
            member_id=ids["admin"],
            action="article.scheduled_publish",
            target_id="article-test",
            details={"manual": True},
            created_at=datetime(2026, 11, 11, 8, 0, tzinfo=tz),
        )
        db.add(event)
        db.commit()
        assert report_module.report(db, day)["status"] == "needs_review"
        event.details = {"manual": False}
        db.commit()
        result = report_module.report(db, day)
        assert result["status"] == "needs_review" and result["publication_verified"]
        assert not result["digest_published"]
        issue.status, issue.published_version = "published", 1
        db.add(
            AuditEntry(
                member_id=ids["admin"],
                action="digest.publish",
                target_id=issue.id,
                details={"version": 1, "review_mode": "automatic"},
            )
        )
        db.commit()
        result = report_module.report(db, day)
        assert result["status"] == "passed" and result["digest_automatically_published"]
        # A successful morning generation must not hide the later automatic stage.
        stage = DigestIssue(
            kind="daily",
            edition="interim",
            window_start=issue.window_end,
            window_end=datetime(2026, 11, 11, 10, 0, tzinfo=tz),
            status="draft",
        )
        db.add(stage)
        db.flush()
        db.add(
            AuditEntry(
                member_id=ids["admin"],
                action="digest.catchup_created",
                target_id="daily-catchup-2026-11-11",
                details={"issue_id": stage.id},
            )
        )
        db.commit()
        result = report_module.report(db, day)
        assert result["digest"]["id"] == stage.id and result["status"] == "needs_review"
        assert result["scheduled_digest"]["id"] == issue.id
