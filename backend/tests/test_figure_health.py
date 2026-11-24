from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json

from PIL import Image

from app import figure_worker, reader_figures, supplemental_figures, supplemental_health as health
from app.config import settings
from test_monitor_public import monitor


def test_manual_replacement_failure_recovery_and_reader_source(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    out = BytesIO()
    Image.new("RGB", (320, 220), "navy").save(out, format="PNG")
    picture = out.getvalue()
    source = "https://manual.example/steps"
    original = "https://images.example/old.png"
    replacement = "https://images.example/new.png"
    row = {"id": "guide", "article_id": "story", "document_version_id": "doc", "publisher_origins": [],
           "source_url": source, "preview_url": original, "preview_kind": "raster", "caption": "官方操作手册",
           "dimensions": [320, 220], "sha256": sha256(picture).hexdigest()}
    monkeypatch.setattr(supplemental_figures, "_catalog", lambda: [row])
    monkeypatch.setattr(reader_figures, "read_document_images", lambda _: {"links": []})
    stamp = 1000
    monkeypatch.setattr(health.time, "time", lambda: stamp)
    calls = []
    responses = {}

    def fetch(url, **options):
        calls.append(url)
        if url == source:
            return (f'<main><img src="{replacement}"></main>'.encode(), "text/html", url)
        if url in responses:
            return responses[url], "image/png", url
        raise health.ImportFailure("来源返回 HTTP 404")

    monkeypatch.setattr(health, "download", fetch)
    assert health.refresh_due([row], 1) == {"unavailable": 1}
    assert health.refresh_due([row], 1) == {}
    ref, = reader_figures.reader_figures("story", ["doc"])["image_references"]
    assert "preview_url" not in ref and ref["source_url"] == source
    assert reader_figures.source_qr("story", "doc", reader_figures._source_key(source)).startswith(b"\x89PNG")
    assert health.health_issues([row])[0]["blocked"]
    stamp += health.RETRY_INTERVAL
    changed = BytesIO()
    Image.new("RGB", (320, 220), "red").save(changed, format="PNG")
    responses[replacement] = changed.getvalue()
    assert health.refresh_due([row]) == {"unavailable": 1}
    assert "preview_url" not in health.current_link(row)
    stamp += health.RETRY_INTERVAL
    responses[replacement] = picture
    assert health.refresh_due([row]) == {"healthy": 1}
    ref, = reader_figures.reader_figures("story", ["doc"])["image_references"]
    assert ref["preview_url"] == replacement and health.health_issues([row]) == []
    assert set(calls) == {source, original, replacement}
    calls.clear()
    stamp += health.HEALTHY_INTERVAL - 1
    assert health.refresh_due([row]) == {} and not calls
    stamp += 1
    assert health.refresh_due([row]) == {"healthy": 1} and calls == [replacement]


def test_scheduled_tick_records_completed_work_and_monitor_detects_silence(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(figure_worker, "now", lambda: now)
    calls = []
    monkeypatch.setattr(figure_worker, "refresh_figures", lambda docs, manuals: calls.append((docs, manuals)) or {})
    monkeypatch.setattr(figure_worker, "figure_status", lambda: {
        "documents": 3, "review_candidates": [], "manual_issues": [], "retries": []})
    assert monitor.figure_check(tmp_path, now)[0] == "unknown"
    figure_worker.article_figures_tick.run()
    assert calls == [(2, 1)] and monitor.figure_check(tmp_path, now)[0] == "ok"
    assert monitor.figure_check(tmp_path, now + timedelta(minutes=16))[0] == "critical"
    path = tmp_path / "operations" / "figure-tick.json"
    data = json.loads(path.read_text())
    data["review_candidates"] = [{"source_url": "https://publisher.example/story"}]
    path.write_text(json.dumps(data))
    assert monitor.figure_check(tmp_path, now)[0] == "warning"
