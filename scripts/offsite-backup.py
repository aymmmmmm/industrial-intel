"""Encrypt completed backups with age before copying them to the private cloud directory."""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data/backups"
AGE = ROOT / "data/tools/age/usr/bin/age"
REMOTE = "/home/ubuntu/industrial-intel-backups"
KEY_CONFIRMATION = ROOT / "data/operations/recovery-key-confirmed.json"
NAME = re.compile(r"\d{8}T\d{12}Z")
KEEP_DAYS = 7
KEEP_WEEKS = 8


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


def recipient():
    return (ROOT / "data/credentials/backup-recipient.txt").read_text().strip()


def recovery_key_status():
    """离线保存情况由本人确认。更换备份公钥后，之前的确认自动失效。"""
    try:
        confirmed = json.loads(KEY_CONFIRMATION.read_text())
        if confirmed["recipient"] == recipient():
            return "ok", f"本人已于 {confirmed['confirmed_at'][:10]} 确认另存恢复密钥"
    except (OSError, ValueError, KeyError):
        pass
    return "warning", "恢复密钥只确认保存在 128；另存后请运行 offsite-backup.py --confirm-recovery-key"


def confirm_recovery_key():
    data = {"recipient": recipient(), "confirmed_at": datetime.now(timezone.utc).isoformat()}
    KEY_CONFIRMATION.write_text(json.dumps(data, indent=2) + "\n")


def expired(names, now):
    """返回可清理的备份：保留最近 7 天的全部备份，更早的每周保留最新一份，共 8 周。"""
    keep, weeks = set(), set()
    for name in sorted(names, reverse=True):
        created = datetime.strptime(name[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        week = created.isocalendar()[:2]
        if now - created <= timedelta(days=KEEP_DAYS):
            keep.add(name)
        elif week not in weeks and now - created <= timedelta(days=KEEP_DAYS, weeks=KEEP_WEEKS):
            keep.add(name)
        else:
            continue
        weeks.add(week)
    return sorted(set(names) - keep)


def prune(latest, *, dry_run=False):
    """清理过期备份。只在最新备份已传到云端并校验通过后执行。"""
    now = datetime.now(timezone.utc)
    local = [p.name for p in BASE.iterdir() if NAME.fullmatch(p.name) and (p / "manifest.json").is_file()]
    encrypted = ROOT / "data/backups-encrypted"
    # 云端已有密文，本机只保留最新一份。
    ciphers = [p for p in encrypted.glob("*.tar.age") if p.name != latest + ".tar.age"]
    remote = json.loads(
        remote_python(f"""import json, pathlib
print(json.dumps([p.name for p in pathlib.Path({REMOTE!r}).glob('*.tar.age')]))
""")
    )
    remote_names = [n.removesuffix(".tar.age") for n in remote if NAME.fullmatch(n.removesuffix(".tar.age"))]
    if latest not in local or latest not in remote_names:
        raise ValueError("最新备份在本机或云端缺失，未清理任何备份")
    plan = {
        "local": expired(local, now),
        "encrypted": sorted(p.name for p in ciphers if p.name.removesuffix(".tar.age") in remote_names),
        "remote": expired(remote_names, now),
    }
    if dry_run:
        return plan
    for name in plan["local"]:
        shutil.rmtree(BASE / name)
    for name in plan["encrypted"]:
        (encrypted / name).unlink()
    if plan["remote"]:
        remote_python(f"""import pathlib
for name in {plan["remote"]!r}:
    (pathlib.Path({REMOTE!r}) / (name + '.tar.age')).unlink(missing_ok=True)
""")
    return plan


def copy_backup(backup):
    if backup.parent != BASE.resolve() or not NAME.fullmatch(backup.name):
        raise ValueError("Choose a completed timestamped project backup")
    manifest = json.loads((backup / "manifest.json").read_text())
    for name in ("database.dump", "originals.tar.gz"):
        if digest(backup / name) != manifest["files"][name]["sha256"]:
            raise ValueError("Local backup checksum mismatch")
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
                [str(AGE), "-r", recipient(), "-o", str(staged), str(package)],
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
    }
    state(report)
    print(json.dumps(report))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", nargs="?", type=Path)
    parser.add_argument("--confirm-recovery-key", action="store_true", help="确认本人已离线另存恢复密钥")
    parser.add_argument("--list-expired", action="store_true", help="只列出可清理的备份，不删除")
    args = parser.parse_args()
    if args.confirm_recovery_key:
        confirm_recovery_key()
        print("已记录恢复密钥的离线保存确认")
        return
    if args.list_expired:
        latest = max(p.name for p in BASE.iterdir() if NAME.fullmatch(p.name))
        print(json.dumps(prune(latest, dry_run=True), indent=2))
        return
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
        # 清理失败不影响已完成的备份，错误保留在服务日志中。
        print(json.dumps({"pruned": {k: len(v) for k, v in prune(backup.name).items()}}))


if __name__ == "__main__":
    main()
