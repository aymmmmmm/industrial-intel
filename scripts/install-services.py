"""安装 systemd 用户服务。所有服务都从生产快照运行；没有快照的新环境从当前目录运行。"""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CURRENT = ROOT.parent / "industrial-intel-runtime/current"
APP = CURRENT if CURRENT.exists() else ROOT
PYTHON = ROOT / "backend/.venv/bin/python"
DEST = Path.home() / ".config/systemd/user"
TARGET = "industrial-intel.target"
TIMERS = ("industrial-intel-backup.timer", "industrial-intel-monitor.timer")
CELERY = [PYTHON, "-m", "celery", "-A", "app.worker:celery"]
WORKER = [*CELERY, "worker", "--loglevel=INFO"]
COMMANDS = {
    "api": [PYTHON, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8769"],
    "imports": [*WORKER, "--concurrency=2", "-Q", "celery", "--hostname=imports@%h"],
    "generation": [*WORKER, "--concurrency=1", "-Q", "generation", "--hostname=generation@%h"],
    "scheduler": [
        *CELERY,
        "beat",
        "--loglevel=INFO",
        f"--schedule={ROOT / 'data/celerybeat-schedule'}",
        f"--pidfile={ROOT / 'data/celerybeat.pid'}",
    ],
}


def run(*args):
    subprocess.run(args, check=True)


def command(arguments):
    # Percent signs in Celery host names must survive systemd specifier expansion.
    return " ".join(shlex.quote(str(arg).replace("%", "%%")) for arg in arguments)


def unit_files(compose):
    wait = command([PYTHON, APP / "scripts/wait-services.py"])
    start = [compose, "--env-file", ROOT / ".env", "-f", APP / "deploy/compose.yaml", "up", "-d", "--no-recreate"]
    files = {
        "industrial-intel-infra.service": f"""[Unit]
Description=Industrial Intel PostgreSQL and Redis
PartOf={TARGET}
StartLimitIntervalSec=0

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory={APP}
ExecStart={command(start)}
ExecStart={wait}
TimeoutStartSec=180
Restart=on-failure
RestartSec=10
UMask=0077
"""
    }
    for name, arguments in COMMANDS.items():
        files[f"industrial-intel-{name}.service"] = f"""[Unit]
Description=Industrial Intel {name}
Wants=industrial-intel-infra.service
After=industrial-intel-infra.service
PartOf={TARGET}
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory={APP / "backend"}
Environment={json.dumps("PATH=" + os.environ["PATH"])}
ExecStartPre={wait}
ExecStart={command(arguments)}
Restart=always
RestartSec=5
TimeoutStartSec=180
TimeoutStopSec=1200
KillMode=mixed
UMask=0077
"""
    services = " ".join(f"industrial-intel-{name}.service" for name in COMMANDS)
    files[TARGET] = f"""[Unit]
Description=Industrial Intel application
Wants={services} industrial-intel-infra.service

[Install]
WantedBy=default.target
"""
    for template in sorted((ROOT / "deploy/systemd").iterdir()):
        files[template.name] = (
            template.read_text().replace("@APP@", str(APP)).replace("@PYTHON@", str(PYTHON))
        )
    return files


def main():
    compose = shutil.which("docker-compose")
    if not compose:
        raise SystemExit("docker-compose is required on this host.")
    files = unit_files(compose)
    DEST.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (DEST / name).write_text(body)
    run("systemd-analyze", "--user", "verify", *[str(DEST / name) for name in files])
    run("systemctl", "--user", "daemon-reload")
    run("systemctl", "--user", "enable", "--now", TARGET, *TIMERS)
    print(f"服务已安装，代码目录为 {APP}。已在运行的服务需重启后才会使用新的设置。")


if __name__ == "__main__":
    main()
