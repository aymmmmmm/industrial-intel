"""构建并切换生产代码快照。数据库迁移需先按升级文档人工执行。"""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

from release_manifest import migration_heads

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT.parent / "industrial-intel-runtime"
SERVICES = ["industrial-intel-" + name + ".service" for name in ("api", "imports", "generation", "scheduler")]
HEALTH_URL = "http://127.0.0.1:8769/api/health"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def state_root(runtime):
    """返回保存 .env 和 data 的目录。快照通过符号链接共用这两项。"""
    data = runtime / "current/data"
    return data.resolve().parent if data.exists() else ROOT


def build(runtime):
    if git("status", "--porcelain"):
        raise SystemExit("工作区有未提交的改动，请先提交再构建")
    if not (ROOT / "admin/node_modules").exists():
        raise SystemExit("请先在 admin 目录执行 npm ci")
    commit = git("rev-parse", "HEAD")
    name = datetime.now().strftime("%Y%m%d-") + commit[:7]
    target, pending = runtime / name, runtime / (name + ".partial")
    if target.exists():
        raise SystemExit(f"快照 {name} 已存在")
    shutil.rmtree(pending, ignore_errors=True)
    pending.mkdir(parents=True, mode=0o700)
    archive = subprocess.Popen(["git", "archive", commit], cwd=ROOT, stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(pending)], stdin=archive.stdout, check=True)
    if archive.wait():
        raise SystemExit("导出代码失败")
    subprocess.run(["npm", "run", "build", "--prefix", "admin"], cwd=ROOT, check=True)
    shutil.copytree(ROOT / "admin/dist", pending / "admin/dist")
    state = state_root(runtime)
    for shared in (".env", "data"):
        (pending / shared).symlink_to(state / shared)
    phone = state / "miniprogram/phone.config.json"
    if phone.exists():
        shutil.copy2(phone, pending / "miniprogram/phone.config.json")
    manifest = {
        "commit": commit,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "migration": migration_heads(pending / "backend/migrations/versions")[0],
    }
    (pending / "release.json").write_text(json.dumps(manifest, indent=2) + "\n")
    pending.rename(target)
    return target


def database():
    sys.path.insert(0, str(ROOT / "backend"))
    from app.db import SessionLocal

    return SessionLocal()


def database_revision():
    from sqlalchemy import text

    with database() as db:
        return db.scalar(text("select version_num from alembic_version"))


def running_tasks():
    from sqlalchemy import func, select

    with database() as db:
        from app.models import CollectionRun, DigestTask, EditorialReviewTask, GenerationTask, ImportTask

        models = (CollectionRun, DigestTask, EditorialReviewTask, GenerationTask, ImportTask)
        return sum(
            db.scalar(select(func.count()).select_from(m).where(m.status == "processing")) for m in models
        )


def systemctl(action, *units):
    subprocess.run(["systemctl", "--user", action, *units], check=True)


def healthy(wait=timedelta(seconds=60)):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + wait.total_seconds()
    while time.monotonic() < deadline:
        try:
            with opener.open(HEALTH_URL, timeout=5) as response:
                if json.loads(response.read(1024)).get("status") == "ok":
                    return True
        except (OSError, ValueError):
            pass
        time.sleep(2)
    return False


def point_current(runtime, target):
    link = runtime / "current.new"
    link.unlink(missing_ok=True)
    link.symlink_to(target)
    os.replace(link, runtime / "current")


def activate(runtime, name, *, wait_seconds=1200):
    target = runtime / name
    if name.endswith(".partial") or not (target / "release.json").is_file():
        raise SystemExit(f"没有可用的快照 {name}")
    expected = migration_heads(target / "backend/migrations/versions")[0]
    if (actual := database_revision()) != expected:
        raise SystemExit(f"数据库版本为 {actual}，此快照需要 {expected}；请先按升级文档处理迁移")
    previous = (runtime / "current").resolve() if (runtime / "current").exists() else None
    # 先停止调度，等正在执行的任务结束，再切换代码。
    systemctl("stop", SERVICES[-1])
    deadline = time.monotonic() + wait_seconds
    while running_tasks():
        if time.monotonic() >= deadline:
            systemctl("start", SERVICES[-1])
            raise SystemExit("仍有任务正在执行，未切换；已恢复定时调度")
        time.sleep(5)
    point_current(runtime, target)
    systemctl("restart", *SERVICES)
    if healthy():
        return previous
    if previous:
        point_current(runtime, previous)
        systemctl("restart", *SERVICES)
        raise SystemExit(f"新快照未通过健康检查，已切回 {previous.name}")
    raise SystemExit("新快照未通过健康检查，且没有可切回的快照")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=RUNTIME, help="快照所在目录")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build", help="从当前提交构建快照，不影响正在运行的服务")
    switch = commands.add_parser("activate", help="切换到指定快照；切回旧版本也使用此命令")
    switch.add_argument("name")
    args = parser.parse_args()
    if args.command == "build":
        print(build(args.runtime.resolve()))
    else:
        previous = activate(args.runtime.resolve(), args.name)
        print(f"已切换到 {args.name}" + (f"；上一版本为 {previous.name}" if previous else ""))


if __name__ == "__main__":
    main()
