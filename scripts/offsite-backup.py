"""Encrypt completed backups with age before copying them to the private cloud directory."""

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/backups"
AGE = ROOT / "data/tools/age/usr/bin/age"
REMOTE = "/home/ubuntu/industrial-intel-backups"


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def connection():
    cfg = json.loads((ROOT / "data/phone-gateway.json").read_text())
    target = cfg["ssh_user"] + "@" + cfg["host"]
    options = [
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=8",
        "-o",
        "ServerAliveInterval=10",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "UserKnownHostsFile=" + cfg["known_hosts_path"],
        "-i",
        cfg["ssh_private_key_path"],
    ]
    return target, options


def remote_python(code):
    target, options = connection()
    return subprocess.run(
        ["ssh", *options, target, "python3 -c " + shlex.quote(code)],
        capture_output=True,
        text=True,
        timeout=45,
        check=True,
    ).stdout


def state(data):
    path = ROOT / "data/operations/offsite-backup.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2) + "\n")
    pending.replace(path)


def copy_backup(backup):
    if backup.parent != BASE.resolve() or not re.fullmatch(
        r"\d{8}T\d{12}Z", backup.name
    ):
        raise ValueError("Choose a completed timestamped project backup")
    manifest = json.loads((backup / "manifest.json").read_text())
    for name in ("database.dump", "originals.tar.gz"):
        if digest(backup / name) != manifest["files"][name]["sha256"]:
            raise ValueError("Local backup checksum mismatch")
    recipient = (ROOT / "data/credentials/backup-recipient.txt").read_text().strip()
    output = ROOT / "data/backups-encrypted"
    output.mkdir(mode=0o700, exist_ok=True)
    cipher = output / (backup.name + ".tar.age")
    if not cipher.exists():
        with tempfile.TemporaryDirectory(dir=output) as tmp:
            package = Path(tmp) / "backup.tar"
            with tarfile.open(package, "w") as tar:
                for name in ("manifest.json", "database.dump", "originals.tar.gz"):
                    tar.add(backup / name, arcname=name, recursive=False)
            staged = Path(tmp) / "backup.age"
            subprocess.run(
                [str(AGE), "-r", recipient, "-o", str(staged), str(package)],
                check=True,
                timeout=180,
            )
            staged.replace(cipher)
    checksum = digest(cipher)
    destination = REMOTE + "/" + cipher.name
    existing = remote_python(f"""from pathlib import Path
import hashlib
p=Path({destination!r})
p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
p.parent.chmod(0o700)
print(hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else '')
""").strip()
    if existing and existing != checksum:
        raise ValueError(
            "Remote completed backup has a different checksum; not overwritten"
        )
    if not existing:
        target, options = connection()
        subprocess.run(
            ["scp", *options, str(cipher), target + ":" + destination + ".partial"],
            check=True,
            timeout=240,
        )
        remote_python(f"""from pathlib import Path
import hashlib
p=Path({destination + ".partial"!r})
assert hashlib.sha256(p.read_bytes()).hexdigest()=={checksum!r}, 'Checksum mismatch'
p.chmod(0o600)
p.replace({destination!r})
""")
    report = {
        "success": True,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "backup_created_at": manifest["created_at"],
        "backup": backup.name,
        "ciphertext": cipher.name,
        "sha256": checksum,
        "bytes": cipher.stat().st_size,
        "remote_path": destination,
        "encrypted": True,
        "recovery_key_offline_copy": "pending",
    }
    state(report)
    print(json.dumps(report))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", nargs="?", type=Path)
    args = parser.parse_args()
    with (BASE / ".offsite.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backup = args.backup or max(
            p.parent
            for p in BASE.glob("*/manifest.json")
            if not p.parent.name.endswith(".partial")
        )
        try:
            copy_backup(backup.resolve())
        except Exception as exc:
            # Command arguments and remote stderr can contain environment details; keep the status concise.
            state(
                {
                    "success": False,
                    "checked_at": datetime.now(timezone.utc).isoformat(),
                    "error": type(exc).__name__,
                    "backup": backup.name,
                }
            )
            raise


if __name__ == "__main__":
    main()
