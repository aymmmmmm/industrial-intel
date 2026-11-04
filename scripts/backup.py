"""Create a private backup of PostgreSQL and the original source documents."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/backups"


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def main():
    os.umask(0o077)
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (BASE / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        pending = BASE / (name + ".partial")
        pending.mkdir(mode=0o700)
        dump = pending / "database.dump"
        command = ["docker-compose", "--env-file", str(ROOT / ".env"), "-f",
                   str(ROOT / "deploy/compose.yaml"), "exec", "-T", "postgres",
                   "pg_dump", "-U", "intel", "-d", "intel", "--format=custom"]
        with dump.open("wb") as stream:
            subprocess.run(command, stdout=stream, check=True, timeout=300)
        originals = ROOT / "data/originals"
        archive = pending / "originals.tar.gz"
        with tarfile.open(archive, "w:gz", dereference=False) as tar:
            if originals.exists():
                for path in sorted(originals.iterdir()):
                    if path.is_file() and not path.is_symlink():
                        tar.add(path, arcname="originals/" + path.name, recursive=False)
        manifest = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": {path.name: {"bytes": path.stat().st_size, "sha256": digest(path)}
                      for path in (dump, archive)},
            "scope": "PostgreSQL and original source files; no private keys or model credentials",
            "off_host_copy": False,
        }
        (pending / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        final = BASE / name
        pending.rename(final)
        print(final)
        if (ROOT / "data/credentials/backup-recipient.txt").exists():
            subprocess.run(["/usr/bin/python3", str(ROOT / "scripts/offsite-backup.py"), str(final)],
                           check=True, timeout=480)


if __name__ == "__main__":
    main()
