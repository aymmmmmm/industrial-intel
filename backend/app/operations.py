"""Read the independently collected runtime snapshot for administrators."""

import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from .auth import require_admin
from .config import settings
from .models import Member

router = APIRouter()


@router.get("/api/admin/operations")
def operations(_member: Member = Depends(require_admin)):
    path = settings.data_dir / "operations/latest.json"
    try:
        snapshot = json.loads(path.read_text())
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(snapshot["checked_at"])).total_seconds()
        if age < -60 or age > 180:
            snapshot["stale"] = True
            snapshot["status"] = "unknown"
        else:
            snapshot["stale"] = False
        return snapshot
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "status": "unknown",
            "stale": True,
            "checked_at": None,
            "checks": [],
            "sources": [],
            "tasks": [],
        }
