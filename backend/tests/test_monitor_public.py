"""The public status must not be inferred from cloud loopback health."""

import importlib.util
import io
import json
from pathlib import Path
from unittest.mock import MagicMock
from urllib.error import HTTPError, URLError

spec = importlib.util.spec_from_file_location(
    "runtime_monitor", Path(__file__).resolve().parents[2] / "scripts/monitor.py"
)
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


def configure(tmp_path, monkeypatch):
    config = tmp_path / "miniprogram/phone.config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"apiBase": "https://api.example.test/api"}))
    monkeypatch.setattr(monitor, "ROOT", tmp_path)
    opener = MagicMock()
    monkeypatch.setattr(monitor.urllib.request, "build_opener", lambda *args: opener)
    return opener


def test_healthy_public_json(tmp_path, monkeypatch):
    opener = configure(tmp_path, monkeypatch)
    response = opener.open.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b'{"status":"ok"}'
    result = monitor.public_health()
    assert result["status"] == "ok"
    assert "不代表手机验收" in result["detail"]


def test_tencent_filing_block(tmp_path, monkeypatch):
    opener = configure(tmp_path, monkeypatch)
    opener.open.side_effect = [
        URLError("TLS EOF"),
        HTTPError(
            "http://api.example.test",
            302,
            "redirect",
            {"Location": "https://dnspod.qcloud.com/static/webblock.html?d=example.test"},
            io.BytesIO(),
        ),
    ]
    result = monitor.public_health()
    assert result["status"] == "critical"
    assert "备案阻断" in result["detail"]


def test_unknown_connection_failure_is_not_called_filing_block(tmp_path, monkeypatch):
    opener = configure(tmp_path, monkeypatch)
    opener.open.side_effect = URLError("timeout")
    result = monitor.public_health()
    assert result["status"] == "critical"
    assert "备案" not in result["detail"]


def test_200_html_is_not_healthy_api(tmp_path, monkeypatch):
    opener = configure(tmp_path, monkeypatch)
    response = opener.open.return_value.__enter__.return_value
    response.status = 200
    response.read.return_value = b"<html>blocked</html>"
    assert monitor.public_health()["status"] == "critical"
