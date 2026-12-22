from datetime import datetime, timezone

from app import collection_api
from app.config import settings
from app.models import AuditEntry
from conftest import sign_in


def test_collection_plans_show_morning_supply_to_admin_only(admin, monkeypatch):
    client, sessions, ids = admin
    endpoint = "/api/admin/collection/plans"
    at = datetime(2026, 11, 26, 23, 16, tzinfo=timezone.utc)
    monkeypatch.setattr(collection_api, "now", lambda: at)
    monkeypatch.setattr(settings, "morning_supply_enabled", False)

    assert client.get(endpoint).json()["morning_supply"] == {
        "enabled": False,
        "today": "2026-11-27",
        "latest": None,
    }

    def save(day, created_at, status, message, **details):
        return AuditEntry(
            member_id=ids["admin"],
            action="collection.morning_supply",
            target_id=day,
            created_at=datetime.fromisoformat(created_at),
            details={"status": status, "message": message, **details},
        )

    with sessions() as db:
        db.add_all(
            [
                save("2026-11-26", "2026-11-25T23:00:00+00:00", "ready", "已有稿件"),
                save("2026-11-27", "2026-11-26T22:45:00+00:00", "waiting", "生成进行中"),
                save(
                    "2026-11-27",
                    "2026-11-26T23:00:00+00:00",
                    "promoted",
                    "已将相近主题排入原文读取",
                    title="化工装置软测量案例",
                    item_id="item1",
                ),
            ]
        )
        db.commit()
    monkeypatch.setattr(settings, "morning_supply_enabled", True)

    info = client.get(endpoint).json()["morning_supply"]
    assert info["enabled"] is True
    assert info["today"] == "2026-11-27"
    assert info["latest"] == {
        "day": "2026-11-27",
        "status": "promoted",
        "message": "已将相近主题排入原文读取",
        "title": "化工装置软测量案例",
        "item_id": "item1",
        "created_at": "2026-11-26T23:00:00+00:00",
    }
    sign_in(client, "reader")
    assert client.get(endpoint).status_code == 403
