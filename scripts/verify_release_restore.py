"""Rehearse a failed upgrade and backup recovery exclusively in a temporary database."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
COMPOSE = runpy.run_path(str(ROOT / "scripts/verify-backup.py"))["COMPOSE"]


def fingerprint(engine):
    """Compare all backed-up rows; emit only hashes and counts, never row contents."""
    from sqlalchemy import inspect, text

    output = {}
    with engine.connect() as conn:
        for name in sorted(inspect(conn).get_table_names()):
            quoted = engine.dialect.identifier_preparer.quote(name)
            rows = conn.execute(
                text(f"SELECT row_to_json(t)::text FROM {quoted} AS t")
            ).scalars()
            hashes = sorted(hashlib.sha256(row.encode()).hexdigest() for row in rows)
            output[name] = {
                "rows": len(hashes),
                "sha256": hashlib.sha256("\n".join(hashes).encode()).hexdigest(),
            }
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", type=Path)
    parser.add_argument(
        "--output", type=Path, default=ROOT / "artifacts/release-readiness/restore.json"
    )
    args = parser.parse_args()
    os.umask(0o077)
    backup = args.backup.resolve()
    if backup.parent != (ROOT / "data/backups").resolve() or backup.name.endswith(
        ".partial"
    ):
        parser.error("Use a completed backup from this project's data/backups")
    # Reuse the existing checksum, original-archive and published-content verification.
    verified = subprocess.run(
        [sys.executable, str(ROOT / "scripts/verify-backup.py"), str(backup)],
        check=True,
        capture_output=True,
        text=True,
        timeout=360,
    )
    content_check = json.loads(verified.stdout.splitlines()[-1])
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import DBAPIError
    from app.config import settings

    database = "intel_releasecheck_" + secrets.token_hex(6)
    created = False
    engine = None

    def restore():
        nonlocal created
        subprocess.run(
            COMPOSE + ["createdb", "-U", "intel", "-T", "template0", database],
            check=True,
        )
        created = True
        with (backup / "database.dump").open("rb") as dump:
            subprocess.run(
                COMPOSE
                + [
                    "pg_restore",
                    "-U",
                    "intel",
                    "--exit-on-error",
                    "--no-owner",
                    "--no-acl",
                    "-d",
                    database,
                ],
                stdin=dump,
                check=True,
                timeout=300,
            )

    try:
        restore()
        url = make_url(settings.database_url).set(database=database)
        engine = create_engine(url)
        before = fingerprint(engine)
        # Represent an upgrade that committed one step before a later step failed.
        with engine.begin() as conn:
            conn.execute(
                text("CREATE TABLE release_upgrade_marker (id integer PRIMARY KEY)")
            )
            conn.execute(text("INSERT INTO release_upgrade_marker VALUES (1)"))
            conn.execute(
                text(
                    "UPDATE articles SET title = 'release recovery verification' "
                    "WHERE id = (SELECT id FROM articles ORDER BY id LIMIT 1)"
                )
            )
        failed = False
        try:
            with engine.begin() as conn:
                conn.execute(text("SELECT 1 / 0"))
        except DBAPIError:
            failed = True
        assert failed and fingerprint(engine) != before, (
            "Failure injection did not change isolated state"
        )
        engine.dispose()
        subprocess.run(COMPOSE + ["dropdb", "-U", "intel", database], check=True)
        created = False
        restore()
        engine = create_engine(url)
        after = fingerprint(engine)
        assert before == after, "Restored database differs from pre-upgrade state"
        report = {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "success": True,
            "backup": backup.name,
            "failure_injected": failed,
            "all_table_hashes_match": True,
            "tables_checked": len(before),
            "row_counts": {k: v["rows"] for k, v in after.items()},
            "content_check": content_check,
            "live_database_modified": False,
            "scope": "Committed migration-step failure and database backup recovery; not live deployment rollback",
        }
    finally:
        if engine is not None:
            engine.dispose()
        if created:
            subprocess.run(COMPOSE + ["dropdb", "-U", "intel", database], check=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
