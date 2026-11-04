"""Start the installed Linux WeChat developer tool on a private virtual display."""

import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/wechat-devtools"
STATE = DATA / "processes.json"
INSTALL = (
    Path.home()
    / ".local/opt/wechat-devtools-2.02.2609240-2/opt/apps/io.github.msojocs.wechat-devtools-linux/files/bin"
)
DISPLAY_BIN = Path.home() / ".local/opt/wechat-display/usr/bin/Xvfb"


def owned(pid, expected):
    try:
        command = Path(f"/proc/{pid}/cmdline").read_text().replace("\0", " ")
        return expected in command and os.getpgid(pid) == pid
    except (OSError, ProcessLookupError):
        return False


def main():
    parser = argparse.ArgumentParser(description="128 本机微信开发者工具")
    parser.add_argument("action", choices=["start", "status", "stop"])
    args = parser.parse_args()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    expected = {"app": "dbus-run-session", "display": str(DISPLAY_BIN)}
    if args.action == "stop":
        for key in ["app", "display"]:
            pid = state.get(key)
            if pid and owned(pid, expected[key]):
                os.killpg(pid, signal.SIGTERM)
        print("本项目开发者工具及专用显示已请求停止")
        return
    if args.action == "start":
        launcher = INSTALL / "bin/wechat-devtools"
        if not launcher.exists() or not DISPLAY_BIN.exists():
            parser.error("本机工具未安装，请先按 docs/wechat-devtools-20261103.md 安装")
        DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
        auth = DATA / "Xauthority"
        auth.touch(mode=0o600)
        env = {
            **os.environ,
            "DISPLAY": ":99",
            "XAUTHORITY": str(auth),
            "XDG_CONFIG_HOME": str(DATA / "config"),
            "NODE_OPTIONS": "--require=" + str(ROOT / "scripts/wechat/bind-local.cjs"),
            "TZ": "Asia/Shanghai",
        }
        if not state.get("display") or not owned(state["display"], expected["display"]):
            if Path("/tmp/.X11-unix/X99").exists():
                parser.error("显示 :99 已被其他进程占用，不会覆盖")
            subprocess.run(
                ["xauth", "-f", str(auth), "add", ":99", ".", secrets.token_hex(16)],
                check=True,
            )
            with (DATA / "display.log").open("ab") as log:
                proc = subprocess.Popen(
                    [
                        str(DISPLAY_BIN),
                        ":99",
                        "-screen",
                        "0",
                        "1440x1000x24",
                        "-nolisten",
                        "tcp",
                        "-auth",
                        str(auth),
                    ],
                    env=env,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
            state["display"] = proc.pid
            STATE.write_text(json.dumps(state, indent=2))
            time.sleep(1)
            if proc.poll() is not None:
                parser.error(
                    "虚拟显示启动失败，请查看 data/wechat-devtools/display.log"
                )
        if not state.get("app") or not owned(state["app"], expected["app"]):
            with (DATA / "devtools.log").open("ab") as log:
                proc = subprocess.Popen(
                    [
                        "dbus-run-session",
                        "--",
                        str(launcher),
                        "--remote-debugging-address=127.0.0.1",
                        "--remote-debugging-port=9420",
                        "--disable-gpu",
                    ],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
            state.update(
                app=proc.pid,
                launcher=str(launcher),
                display_name=":99",
                debug_port=9420,
            )
            STATE.write_text(json.dumps(state, indent=2))
            STATE.chmod(0o600)
    for key, match in expected.items():
        pid = state.get(key)
        print(
            f"{key}: "
            + (f"running pid={pid}" if pid and owned(pid, match) else "stopped")
        )


if __name__ == "__main__":
    main()
