"""Wait for this application's database and queue before starting its services."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from sqlalchemy import text
from redis import Redis
from app.config import settings
from app.db import engine

queue = Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=3)
for attempt in range(60):
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        queue.ping()
        print("Database and queue are available.")
        break
    except Exception:
        if attempt == 59:
            raise SystemExit("Database or queue did not become available within the startup window.")
        time.sleep(2)
