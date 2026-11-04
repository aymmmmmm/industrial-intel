"""Restore a backup into a temporary database and validate published content without changing live data."""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/backups"
COMPOSE = ["docker-compose", "--env-file", str(ROOT / ".env"), "-f", str(ROOT / "deploy/compose.yaml"),
           "exec", "-T", "postgres"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", type=Path)
    args = parser.parse_args()
    backup = args.backup.resolve()
    if backup.parent != BASE.resolve() or backup.name.endswith(".partial"):
        parser.error("Choose a completed backup in this project's data/backups directory.")
    manifest = json.loads((backup / "manifest.json").read_text())
    for filename in ("database.dump", "originals.tar.gz"):
        check = hashlib.sha256()
        with (backup / filename).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                check.update(chunk)
        assert check.hexdigest() == manifest["files"][filename]["sha256"], "Backup checksum mismatch"
    with tarfile.open(backup / "originals.tar.gz") as archive:
        originals_count = len(archive.getmembers())
        for member in archive.getmembers():
            assert member.isfile() and member.name.startswith("originals/")
            stream = archive.extractfile(member)
            while stream.read(1024 * 1024):
                pass
    database = "intel_restorecheck_" + secrets.token_hex(6)
    created = False
    try:
        subprocess.run(COMPOSE + ["createdb", "-U", "intel", "-T", "template0", database], check=True)
        created = True
        with (backup / "database.dump").open("rb") as dump:
            subprocess.run(COMPOSE + ["pg_restore", "-U", "intel", "--exit-on-error", "--no-owner",
                                      "--no-acl", "-d", database], stdin=dump, check=True, timeout=300)
        sys.path.insert(0, str(ROOT / "backend"))
        from sqlalchemy import create_engine, select, func
        from sqlalchemy.engine import make_url
        from sqlalchemy.orm import Session
        from app.config import settings
        from app.models import Article, ArticleVersion, DigestIssue, Member, ReaderArticleState, TopicFollow
        from app.content import article_data
        from app.digests import issue_data
        engine = create_engine(make_url(settings.database_url).set(database=database))
        try:
            with Session(engine) as db:
                articles = db.scalars(select(Article).where(Article.status == "published")).all()
                for article in articles:
                    version = db.scalar(select(ArticleVersion).where(
                        ArticleVersion.article_id == article.id, ArticleVersion.number == article.published_version))
                    assert version is not None
                    assert article_data(db, article, version)["content"]
                issues = db.scalars(select(DigestIssue).where(DigestIssue.status == "published")).all()
                for issue in issues:
                    assert issue_data(db, issue, public=True)["content"]
                report = {
                    "success": True, "backup": backup.name, "published_articles": len(articles),
                    "published_digests": len(issues), "original_files": originals_count,
                    "members": db.scalar(select(func.count()).select_from(Member)),
                    "reader_states": db.scalar(select(func.count()).select_from(ReaderArticleState)),
                    "topic_follows": db.scalar(select(func.count()).select_from(TopicFollow)),
                    "live_database_modified": False,
                }
        finally:
            engine.dispose()
    finally:
        if created:
            subprocess.run(COMPOSE + ["dropdb", "-U", "intel", database], check=True)
    out = ROOT / "artifacts/phone-readiness-20261104/backup-restore-check.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
