import json

import httpx
import pytest

from app import deepseek_provider as p, worker, digest_worker as dw
from app.codex_provider import GenerationFailure
from app.config import settings
from test_generation import ready as ready, request, output
from test_digests import published as published, create, output as digest_output


@pytest.fixture
def run(tmp_path):
    key = tmp_path / "key"
    key.write_text("test-private-key")
    key.chmod(0o600)
    directory = tmp_path / "run"
    directory.mkdir()
    (directory / "schema.json").write_text('{"type":"object"}')
    (directory / "prompt.txt").write_text("Return JSON with source evidence.")
    return directory, key


def connect(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(
        p.httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs)
    )


def invoke(run):
    directory, key = run
    return p.run_deepseek(directory, "deepseek-flash", "low", 60, key, 4096)


def envelope(content='{"answer":1}', finish="stop"):
    return {
        "model": "deepseek-flash",
        "choices": [
            {
                "finish_reason": finish,
                "message": {"content": content, "reasoning_content": "private reasoning"},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
    }


def test_json_request_usage_and_private_logs(run, monkeypatch):
    def handler(req):
        assert str(req.url) == p.API_URL
        assert req.headers["Authorization"] == "Bearer test-private-key"
        body = json.loads(req.content)
        assert body["response_format"] == {"type": "json_object"}
        assert body["thinking"] == {"type": "enabled"}
        assert body["reasoning_effort"] == "low"
        return httpx.Response(200, json=envelope())

    connect(monkeypatch, handler)
    result, usage = invoke(run)
    assert result == {"answer": 1}
    assert usage["total_tokens"] == 30
    logs = "".join(f.read_text() for f in run[0].iterdir())
    assert "test-private-key" not in logs
    assert "private reasoning" not in logs


def test_weekly_review_waits_for_json_and_keeps_total_deadline(run, monkeypatch):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    finish = threading.Event()

    class SlowResponse(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            try:
                self.wfile.write(b" ")
                self.wfile.flush()
                time.sleep(0.15)
                self.wfile.write(b" ")
                self.wfile.flush()
                if self.path == "/deadline":
                    finish.wait(timeout=2)
                else:
                    time.sleep(0.15)
                self.wfile.write(json.dumps(envelope()).encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowResponse)
    monkeypatch.setattr(p, "API_URL", f"http://127.0.0.1:{server.server_port}/review")
    monkeypatch.setattr(p, "DEFAULT_IO_TIMEOUT", 0.05)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    directory, key = run
    try:
        with pytest.raises(GenerationFailure) as normal:
            p.run_deepseek(directory, "deepseek-flash", "low", 2, key, 4096)
        assert normal.value.code == "timeout"

        answer, _ = p.run_deepseek(directory, "deepseek-flash", "low", 2, key, 4096, full_read_budget=True)
        assert answer == {"answer": 1}

        # One late body chunk resets the socket timeout, then the server waits.
        monkeypatch.setattr(p, "API_URL", f"http://127.0.0.1:{server.server_port}/deadline")
        (directory / "response.json").unlink()
        with pytest.raises(GenerationFailure) as weekly:
            p.run_deepseek(directory, "deepseek-flash", "low", 0.22, key, 4096, full_read_budget=True)
        assert weekly.value.code == "timeout" and "超过 0.22 秒" in str(weekly.value)
        execution = json.loads((directory / "execution.json").read_text())
        assert execution["outcome"] == "failed" and execution["http_status"] == 200
        assert not (directory / "response.json").exists()
    finally:
        finish.set()
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize(
    "status,code",
    [
        (401, "authentication"),
        (402, "insufficient_balance"),
        (429, "rate_limit"),
        (500, "http_error"),
    ],
)
def test_http_errors_do_not_retry_or_leak_body(run, monkeypatch, status, code):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(status, text="test-private-key upstream error")

    connect(monkeypatch, handler)
    with pytest.raises(GenerationFailure) as exc:
        invoke(run)
    assert exc.value.code == code
    assert len(calls) == 1
    assert "test-private-key" not in str(exc.value)
    assert not (run[0] / "response.json").exists()


@pytest.mark.parametrize(
    "body,code",
    [
        (envelope(""), "empty_response"),
        (envelope("{}", "length"), "incomplete_response"),
        (envelope("[]"), "invalid_json"),
        (envelope("not json"), "invalid_json"),
        ([], "invalid_json"),
        ({"choices": [None]}, "invalid_json"),
    ],
)
def test_malformed_or_incomplete_results_rejected(run, monkeypatch, body, code):
    connect(monkeypatch, lambda _: httpx.Response(200, json=body))
    with pytest.raises(GenerationFailure) as exc:
        invoke(run)
    assert exc.value.code == code
    assert not (run[0] / "response.json").exists()


def test_missing_key_never_calls_api(run, monkeypatch):
    run[1].unlink()
    connect(monkeypatch, lambda _: pytest.fail("API must not be called"))
    with pytest.raises(GenerationFailure) as exc:
        invoke(run)
    assert exc.value.code == "missing_key"


def test_deepseek_article_uses_frozen_provider_and_stays_draft(ready, monkeypatch):  # noqa: F811
    client, _, _, document, _ = ready
    monkeypatch.setattr(settings, "generation_provider", "deepseek")
    task = client.post("/api/admin/generations", json=request(document)).json()
    assert task["provider"] == "deepseek"
    calls = []

    def provider(directory, model, effort, *args):
        calls.append((model, effort))
        return output(document), {"total_tokens": 30}

    monkeypatch.setattr("app.model_provider.run_deepseek", provider)
    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: pytest.fail("wrong provider"))
    monkeypatch.setattr(settings, "generation_provider", "codex")
    worker.generate_article.run(task["id"])
    result = client.get("/api/admin/generations/" + task["id"]).json()
    assert result["status"] == "succeeded"
    article = client.get("/api/admin/articles/" + result["article_id"]).json()
    assert article["status"] == "draft" and article["published_version"] is None
    assert calls == [("deepseek-flash", "low")]


@pytest.mark.parametrize("kind", ["daily", "weekly"])
def test_deepseek_digest_uses_same_adapter_and_stays_draft(published, monkeypatch, kind):  # noqa: F811
    from datetime import date, datetime, timedelta, timezone
    from app import digests as d

    client, _, _, _, day = published
    monkeypatch.setattr(settings, "generation_provider", "deepseek")
    if kind == "weekly":
        start = date.fromisoformat(day)
        day = (start + timedelta(days=(4 - start.weekday()) % 7)).isoformat()
    cutoff = datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=timezone.utc)
    monkeypatch.setattr(d, "now", lambda: cutoff + timedelta(days=1))
    issue = create(published, kind, day)

    def provider(directory, model, effort, *args):
        assert (model, effort) == ("deepseek-flash", "low")
        source = json.loads((directory / "source.json").read_text())
        assert source["articles"]
        return digest_output(source), {"total_tokens": 30}

    monkeypatch.setattr("app.model_provider.run_deepseek", provider)
    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: pytest.fail("wrong provider"))
    dw.generate_digest.run(issue["task"]["id"])
    result = client.get("/api/admin/digests/" + issue["id"]).json()
    assert result["task"]["provider"] == "deepseek"
    assert result["task"]["status"] == "succeeded"
    assert result["status"] == "draft"
