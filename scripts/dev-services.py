"""Manage this project's local API and import worker without installing a system service."""
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PYTHON = BACKEND / ".venv/bin/python"
STATE = ROOT / "data/dev-processes.json"
LOGS = ROOT / "data/logs"
COMMANDS = {
    "scheduler": [str(PYTHON), "-m", "celery", "-A", "app.worker:celery", "beat", "--loglevel=INFO", "--schedule=" + str(ROOT / "data/celerybeat-schedule"), "--pidfile=" + str(ROOT / "data/celerybeat.pid")],
    "api": [str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8769"],
    "worker": [str(PYTHON), "-m", "celery", "-A", "app.worker:celery", "worker", "--loglevel=INFO", "--concurrency=2", "-Q", "celery", "--hostname=imports@%h"],
    "generation": [str(PYTHON), "-m", "celery", "-A", "app.worker:celery", "worker", "--loglevel=INFO",
                   "--concurrency=1", "-Q", "generation", "--hostname=generation@%h"],
}


def owned_process(pid):
    try:
        info = Path(f"/proc/{pid}/stat").read_text()
        command = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode()
        return info.split(") ", 1)[1].split()[0] != "Z" and str(PYTHON) in command
    except (OSError, IndexError):
        return False


def read_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n")
    STATE.chmod(0o600)


def main():
    parser = argparse.ArgumentParser(description="本地接口与导入任务进程")
    parser.add_argument("action", choices=["start", "status", "stop"])
    args = parser.parse_args()
    managed = ROOT / "data/systemd-managed.json"
    if managed.exists():
        if args.action == "status":
            names = json.loads(managed.read_text())["services"]
            for name, unit in names.items():
                result = subprocess.run(
                    ["systemctl", "--user", "show", f"industrial-intel-{unit}.service",
                     "--property=ActiveState,MainPID", "--no-pager"],
                    capture_output=True, text=True, check=True,
                )
                print(name + ": " + result.stdout.strip().replace("\n", " "))
        else:
            subprocess.run(
                ["systemctl", "--user", args.action, "industrial-intel.target"], check=True,
            )
        return
    state = read_state()
    if args.action == "start":
        if not PYTHON.exists():
            parser.error("请先安装 backend 依赖")
        LOGS.mkdir(parents=True, exist_ok=True)
        for name, command in COMMANDS.items():
            if name in state and owned_process(state[name]):
                continue
            if name == "api":
                with socket.socket() as check:
                    if check.connect_ex(("127.0.0.1", 8769)) == 0:
                        parser.error("8769 端口已被未登记的进程占用，请先确认并停止该进程")
            with (LOGS / f"{name}.log").open("ab") as log:
                process = subprocess.Popen(command, cwd=BACKEND, stdin=subprocess.DEVNULL,
                                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            state[name] = process.pid
            save_state(state)
        time.sleep(2)
    elif args.action == "stop":
        for name, pid in list(state.items()):
            if owned_process(pid):
                os.killpg(pid, signal.SIGTERM)
                deadline = time.monotonic() + 10
                while owned_process(pid) and time.monotonic() < deadline:
                    time.sleep(0.2)
                if owned_process(pid):
                    print(f"{name}: 仍在退出，保留进程记录，稍后检查日志")
                    continue
            del state[name]
        save_state(state)
    for name in COMMANDS:
        pid = state.get(name)
        print(f"{name}: {'running pid=' + str(pid) if pid and owned_process(pid) else 'stopped'}")


if __name__ == "__main__":
    main()
