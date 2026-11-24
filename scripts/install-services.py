"""Install and take over the existing application processes with user systemd services."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
UNITS = ROOT / "deploy/systemd"
DEST = Path.home() / ".config/systemd/user"
MARKER = ROOT / "data/systemd-managed.json"
TARGET = "industrial-intel.target"
NAMES = {"api": "api", "worker": "imports", "generation": "generation", "scheduler": "scheduler"}


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def command(arguments):
    # Percent signs in Celery host names must survive systemd specifier expansion.
    return " ".join(shlex.quote(str(arg).replace("%", "%%")) for arg in arguments)


def main():
    spec = importlib.util.spec_from_file_location("legacy", ROOT / "scripts/dev-services.py")
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    UNITS.mkdir(parents=True, exist_ok=True)
    DEST.mkdir(parents=True, exist_ok=True)
    compose = shutil.which("docker-compose")
    if not compose:
        raise SystemExit("docker-compose is required on this host.")
    files = {}
    files["industrial-intel-infra.service"] = f"""[Unit]
Description=Industrial Intel PostgreSQL and Redis
PartOf={TARGET}
StartLimitIntervalSec=0

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory={ROOT}
ExecStart={command([compose, '--env-file', ROOT / '.env', '-f', ROOT / 'deploy/compose.yaml', 'up', '-d', '--no-recreate'])}
ExecStart={command([legacy.PYTHON, ROOT / 'scripts/wait-services.py'])}
TimeoutStartSec=180
Restart=on-failure
RestartSec=10
UMask=0077
"""
    for name, args in legacy.COMMANDS.items():
        unit = "industrial-intel-" + NAMES[name] + ".service"
        files[unit] = f"""[Unit]
Description=Industrial Intel {name}
Wants=industrial-intel-infra.service
After=industrial-intel-infra.service
PartOf={TARGET}
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory={legacy.BACKEND}
Environment={json.dumps('PATH=' + os.environ['PATH'])}
ExecStartPre={command([legacy.PYTHON, ROOT / 'scripts/wait-services.py'])}
ExecStart={command(args)}
Restart=always
RestartSec=5
TimeoutStartSec=180
TimeoutStopSec=1200
KillMode=mixed
UMask=0077
"""
    services = " ".join("industrial-intel-" + name + ".service" for name in NAMES.values())
    files[TARGET] = f"""[Unit]
Description=Industrial Intel application
Wants={services} industrial-intel-infra.service

[Install]
WantedBy=default.target
"""
    for name in ("industrial-intel-backup.service", "industrial-intel-backup.timer", "industrial-intel-monitor.service", "industrial-intel-monitor.timer",
                 "industrial-intel-reader-observation.service", "industrial-intel-reader-observation.timer"):
        template = UNITS / name
        if template.exists():
            files[name] = template.read_text().replace("/home/ym/dev/industrial-intel", str(ROOT))
    for name, body in files.items():
        (UNITS / name).write_text(body)
        (DEST / name).write_text(body)
    run("systemd-analyze", "--user", "verify", *[str(DEST / name) for name in files])
    run("systemctl", "--user", "daemon-reload")
    if not MARKER.exists():
        state = legacy.read_state()
        scheduler = state.get("scheduler")
        if scheduler and legacy.owned_process(scheduler):
            os.kill(scheduler, signal.SIGTERM)
            for _ in range(50):
                if not legacy.owned_process(scheduler):
                    break
                time.sleep(0.2)
            if legacy.owned_process(scheduler):
                raise SystemExit("Scheduler has not stopped; application takeover cancelled.")
        check = """from app.worker import celery
ins = celery.control.inspect(timeout=4)
active, reserved = ins.active(), ins.reserved()
assert active is not None and reserved is not None, 'Workers did not respond'
assert not any(active.values()) and not any(reserved.values()), 'Workers still have tasks'
print('Workers have no active or reserved tasks.')
"""
        try:
            if any(legacy.owned_process(state.get(name, -1)) for name in ("worker", "generation")):
                run(str(legacy.PYTHON), "-c", check, cwd=legacy.BACKEND)
        except subprocess.CalledProcessError:
            run(sys.executable, str(ROOT / "scripts/dev-services.py"), "start")
            raise SystemExit("Workers are busy; original services remain in use.")
        run(sys.executable, str(ROOT / "scripts/dev-services.py"), "stop")
    run("systemctl", "--user", "enable", "--now", TARGET)
    MARKER.write_text(json.dumps({"target": TARGET, "services": NAMES}, indent=2) + "\n")
    MARKER.chmod(0o600)
    run("systemctl", "--user", "is-active", *["industrial-intel-" + name + ".service" for name in NAMES.values()])
    if "industrial-intel-backup.timer" in files:
        run("systemctl", "--user", "enable", "--now", "industrial-intel-backup.timer")
    if "industrial-intel-monitor.timer" in files:
        run("systemctl", "--user", "enable", "--now", "industrial-intel-monitor.timer")
    if "industrial-intel-reader-observation.timer" in files:
        run("systemctl", "--user", "enable", "--now", "industrial-intel-reader-observation.timer")
    print("Application services are managed by systemd.")


if __name__ == "__main__":
    main()
