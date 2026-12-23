"""告警、备份清理和生产快照脚本。脚本涉及的远程命令与服务命令均使用替身。"""

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
AT = datetime(2026, 12, 22, 4, tzinfo=timezone.utc)


def load(name, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_script", SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def check(status, key="content_supply"):
    return {"key": key, "label": "日报内容", "status": status, "detail": "最近连续 3 期日报没有内容"}


def test_alerts_wait_repeat_daily_and_report_recovery(monkeypatch):
    alerts = load("alerts", monkeypatch)
    state, sent = {}, []
    steps = [
        (0, "critical", 0),
        (6, "critical", 1),
        (60, "critical", 0),
        (24 * 60 + 7, "critical", 1),
        (24 * 60 + 8, "unknown", 0),
        (24 * 60 + 9, "ok", 1),
        (24 * 60 + 10, "ok", 0),
        # 持续不足 5 分钟的异常不发送，也不发送恢复消息。
        (24 * 60 + 11, "critical", 0),
        (24 * 60 + 12, "ok", 0),
    ]
    for minutes, status, count in steps:
        lines, state = alerts.plan([check(status)], state, AT + timedelta(minutes=minutes))
        assert len(lines) == count, (minutes, lines)
        sent += lines
    assert [line[:5] for line in sent] == ["【严重】日", "【严重】日", "【已恢复】"]


def test_ordinary_warnings_do_not_alert(monkeypatch):
    alerts = load("alerts", monkeypatch)
    _, state = alerts.plan([check("warning", "notification_delivery")], {}, AT)
    assert state == {}


def test_alert_channel_is_optional_private_and_retries_after_failure(tmp_path, monkeypatch):
    alerts = load("alerts", monkeypatch)
    webhook, state = tmp_path / "webhook", tmp_path / "state.json"
    assert alerts.notify([check("critical")], AT, webhook, state)["status"] == "warning"
    webhook.write_text("https://evil.example/robot")
    webhook.chmod(0o600)
    assert alerts.notify([check("critical")], AT, webhook, state)["status"] == "critical"
    webhook.write_text("https://oapi.dingtalk.com/robot/send?access_token=private-token")
    alerts.notify([check("critical")], AT, webhook, state)

    def refuse(*_):
        raise OSError("private-token")

    monkeypatch.setattr(alerts, "send", refuse)
    later = AT + timedelta(minutes=6)
    failed = alerts.notify([check("critical")], later, webhook, state)
    assert failed["status"] == "critical" and "private-token" not in failed["detail"]
    sent = []
    monkeypatch.setattr(alerts, "send", lambda _url, lines: sent.extend(lines))
    assert alerts.notify([check("critical")], later, webhook, state)["status"] == "ok"
    assert len(sent) == 1


@pytest.fixture
def backups(tmp_path, monkeypatch):
    offsite = load("offsite-backup", monkeypatch)
    monkeypatch.setattr(offsite, "ROOT", tmp_path)
    monkeypatch.setattr(offsite, "BASE", tmp_path / "data/backups")
    monkeypatch.setattr(offsite, "KEY_CONFIRMATION", tmp_path / "data/confirmed.json")
    names = []
    for age in range(100):
        name = (datetime.now(timezone.utc) - timedelta(days=age)).strftime("%Y%m%dT%H%M%S000000Z")
        names.append(name)
        folder = tmp_path / "data/backups" / name
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text("{}")
        cipher = tmp_path / "data/backups-encrypted" / (name + ".tar.age")
        cipher.parent.mkdir(exist_ok=True)
        cipher.write_text("x")
    (tmp_path / "data/backups/manual-copy").mkdir()
    return offsite, names, tmp_path / "data"


def test_backup_retention(backups, monkeypatch):
    offsite, names, data = backups
    commands = []

    def remote(code):
        commands.append(code)
        return json.dumps([name + ".tar.age" for name in names[:-1]])

    monkeypatch.setattr(offsite, "remote_python", remote)
    preview = offsite.prune(names[0], dry_run=True)
    assert len(commands) == 1 and len(list((data / "backups").iterdir())) == 101
    offsite.prune(names[0])
    kept = {path.name for path in (data / "backups").iterdir()}
    assert set(names[:7]) <= kept and "manual-copy" in kept
    assert 14 <= len(kept) - 1 <= 17 and names[-1] not in kept
    # 本机只保留最新密文；云端没有的密文不删除。
    left = {path.name.removesuffix(".tar.age") for path in (data / "backups-encrypted").iterdir()}
    assert left == {names[0], names[-1]}
    assert all(name in commands[-1] for name in preview["remote"]) and names[0] not in commands[-1]


def test_nothing_is_deleted_when_the_latest_backup_is_not_offsite(backups, monkeypatch):
    offsite, names, data = backups
    monkeypatch.setattr(offsite, "remote_python", lambda _: json.dumps([names[1] + ".tar.age"]))
    with pytest.raises(ValueError):
        offsite.prune(names[0])
    assert len(list((data / "backups").iterdir())) == 101


def test_recovery_key_confirmation_is_bound_to_the_current_key(backups):
    offsite, _, data = backups
    (data / "credentials").mkdir()
    recipient = data / "credentials/backup-recipient.txt"
    recipient.write_text("age1first")
    assert offsite.recovery_key_status()[0] == "warning"
    offsite.confirm_recovery_key()
    assert offsite.recovery_key_status()[0] == "ok"
    recipient.write_text("age1second")
    assert offsite.recovery_key_status()[0] == "warning"


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    release = load("release", monkeypatch)
    for name in ("old", "new"):
        versions = tmp_path / name / "backend/migrations/versions"
        versions.mkdir(parents=True)
        (versions / "a.py").write_text('revision = "a"\ndown_revision = None\n')
        (tmp_path / name / "release.json").write_text("{}")
    (tmp_path / "current").symlink_to(tmp_path / "old")
    commands = []
    monkeypatch.setattr(release, "systemctl", lambda *args: commands.append(args))
    monkeypatch.setattr(release, "database_revision", lambda: "a")
    monkeypatch.setattr(release, "running_tasks", lambda: 0)
    monkeypatch.setattr(release, "healthy", lambda: True)
    return release, tmp_path, commands


def current(runtime):
    return (runtime / "current").resolve().name


def test_release_switches_and_restarts_every_service(snapshots):
    release, runtime, commands = snapshots
    assert release.activate(runtime, "new").name == "old"
    assert current(runtime) == "new"
    assert commands == [("stop", release.SERVICES[-1]), ("restart", *release.SERVICES)]


def test_release_returns_to_the_previous_snapshot_when_unhealthy(snapshots, monkeypatch):
    release, runtime, _ = snapshots
    monkeypatch.setattr(release, "healthy", lambda: False)
    with pytest.raises(SystemExit, match="已切回 old"):
        release.activate(runtime, "new")
    assert current(runtime) == "old"


def test_release_refuses_wrong_schema_or_running_tasks(snapshots, monkeypatch):
    release, runtime, commands = snapshots
    monkeypatch.setattr(release, "running_tasks", lambda: 1)
    with pytest.raises(SystemExit, match="未切换"):
        release.activate(runtime, "new", wait_seconds=0)
    assert commands[-1] == ("start", release.SERVICES[-1])
    monkeypatch.setattr(release, "database_revision", lambda: "older")
    with pytest.raises(SystemExit, match="数据库版本"):
        release.activate(runtime, "new")
    assert current(runtime) == "old"


def test_every_unit_runs_from_the_production_snapshot(monkeypatch, tmp_path):
    install = load("install-services", monkeypatch)
    monkeypatch.setattr(install, "APP", tmp_path / "current")
    files = install.unit_files("/usr/bin/docker-compose")
    assert len(files) == 10
    for name, body in files.items():
        assert "@APP@" not in body and "@PYTHON@" not in body
        if name.endswith(".service"):
            assert f"WorkingDirectory={tmp_path / 'current'}" in body
