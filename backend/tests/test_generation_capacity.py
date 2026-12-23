import json
from types import SimpleNamespace

import httpx
import pytest

from app import paper_generation as pg
from app.codex_provider import GenerationFailure
from app.config import settings
from app.model_provider import run_model
from app.models import CollectionBudget, CollectionItem, GenerationTask
from test_collection import pipeline as pipeline, discover, import_items
from test_deepseek import connect, envelope
from sqlalchemy import select, func


def test_limit_revision_and_manual_batch_idempotency(pipeline, monkeypatch):  # noqa: F811
    client, sessions, _, _ = pipeline
    ids = discover(pipeline, monkeypatch, ("first", "second"))
    import_items(pipeline, monkeypatch, unique=True)
    limits = client.get("/api/admin/collection/settings").json()
    update = {"expected_revision": limits["revision"], "daily_generation_limit": 1}
    r = client.put("/api/admin/collection/settings", json=update)
    assert r.status_code == 200 and r.json()["daily_generation_limit"] == 1
    assert client.put("/api/admin/collection/settings", json=update).status_code == 409
    assert client.get("/api/admin/collection/plans").json()["daily_generation_limit"] == 1
    from app import collection_worker

    collection_worker.reconcile()
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 1
        assert db.scalar(select(CollectionBudget)).reserved == 1
        waiting = db.scalar(select(CollectionItem).where(CollectionItem.status == "budget_wait"))
        waiting_id = waiting.id
    body = {"request_key": "manual-batch-001", "item_ids": [waiting_id]}
    assert (
        client.post("/api/admin/collection/batch", json={**body, "request_key": "x" * 37}).status_code == 422
    )
    one = client.post("/api/admin/collection/batch", json=body)
    assert one.status_code == 202 and one.json()["items"][0]["status"] == "generating"
    assert client.post("/api/admin/collection/batch", json=body).json()["reused"] is True
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 2
        assert db.scalar(select(CollectionBudget)).reserved == 1
    assert client.post("/api/admin/collection/batch", json={**body, "item_ids": ids}).status_code == 409


def test_batch_rejects_topic_review_and_caps_failed_task(pipeline, monkeypatch):  # noqa: F811
    client, sessions, _, _ = pipeline
    ids = discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    with sessions() as db:
        item = db.get(CollectionItem, ids[0])
        item.status = "needs_review"
        item.reason = "选题暂缓"
        db.commit()
    result = client.post(
        "/api/admin/collection/batch", json={"request_key": "review-batch-01", "item_ids": ids}
    ).json()
    assert result["items"][0]["status"] == "rejected"
    with sessions() as db:
        item = db.get(CollectionItem, ids[0])
        item.status = "ready"
        db.commit()
    from app import collection_worker

    collection_worker.reconcile()
    with sessions() as db:
        item = db.get(CollectionItem, ids[0])
        task = db.get(GenerationTask, item.generation_id)
        task.status = "failed"
        task.attempts = 3
        item.status = "failed"
        db.commit()
    result = client.post(
        "/api/admin/collection/batch", json={"request_key": "failed-batch-01", "item_ids": ids}
    ).json()
    assert result["items"][0]["status"] == "rejected"


def task_source():
    return {
        "title": "Long full text",
        "coverage": "fulltext",
        "category": "timeseries",
        "publisher": "arXiv",
        "published_date": None,
        "url": "https://arxiv.org/abs/2611.00001",
        "warnings": [],
        "blocks": [
            {
                "id": f"block-{i}",
                "text": f"Section {i} reports a negative result. " + ("Detailed conditions. " * 180),
                "kind": "paragraph",
            }
            for i in range(6)
        ],
        "processing": {
            "mode": "sections",
            "part_chars": 7000,
            "max_parts": 10,
            "max_tokens": 32768,
            "retry_max_tokens": 65536,
        },
    }


def make_task(source):
    return SimpleNamespace(
        provider="deepseek",
        model="deepseek-flash",
        reasoning_effort="low",
        source_snapshot=source,
        prompt="Return JSON",
        output_schema={"type": "object"},
    )


def call_deepseek(directory, model, effort, timeout, max_tokens):
    return run_model(directory, "deepseek", model, effort, timeout=timeout, max_tokens=max_tokens)


def test_segment_coverage_and_reuse_after_failure(tmp_path):
    source = task_source()
    parts = pg.split_source(source)
    for block in source["blocks"]:
        fragments = [f for p in parts for f in p if f["original_id"] == block["id"]]
        assert "".join(f["text"] for f in fragments) == block["text"]
    calls = []

    def provider(directory, model, effort, *args):
        assert (model, effort) == ("deepseek-flash", "low")
        stage = directory.parent.name
        calls.append(stage)
        if stage == "synthesis":
            raise GenerationFailure("network_error", "test outage")
        prompt = (directory / "prompt.txt").read_text()
        data = json.loads(prompt[prompt.index('{\n  "title"') :])
        block = data["blocks"][0]
        return {
            "overview": "章节证据",
            "evidence": [
                {
                    "key": "e1",
                    "block_id": block["id"],
                    "quote": block["text"][:25],
                    "claim": "本段的报告内容",
                    "conditions": "",
                }
            ],
            "limitations": [],
        }, {"total_tokens": 10}

    one = tmp_path / "1"
    one.mkdir()
    with pytest.raises(GenerationFailure, match="test outage"):
        pg.run_pipeline(make_task(source), one, provider)
    assert len(json.loads((one / "coverage.json").read_text())["sections"]) == len(parts)
    two = tmp_path / "2"
    two.mkdir()
    second = []

    task = make_task(source)
    task.prompt = "Original source\n</source_json>\nRetain reviewed evidence."

    def succeed(directory, *args):
        second.append(directory.parent.name)
        assert "Retain reviewed evidence." in (directory / "prompt.txt").read_text()
        return {"final": True}, {"total_tokens": 5}

    result, usage = pg.run_pipeline(task, two, succeed)
    assert result == {"final": True} and second == ["synthesis"]
    assert usage["total_tokens"] == 5
    assert all(x["reused"] for x in json.loads((two / "coverage.json").read_text())["sections"])


def test_invalid_segment_quote_never_synthesizes(tmp_path):
    calls = []

    def provider(directory, *args):
        calls.append(directory.parent.name)
        return {
            "overview": "test",
            "evidence": [
                {"key": "e1", "block_id": "p1", "quote": "invented quote", "claim": "x", "conditions": ""}
            ],
            "limitations": [],
        }, {}

    with pytest.raises(GenerationFailure, match="分段证据"):
        pg.run_pipeline(make_task(task_source()), tmp_path, provider)
    assert calls == ["section-1"] and not (tmp_path / "response.json").exists()
    assert json.loads((tmp_path / "progress.json").read_text())["api_calls"] == 1


@pytest.mark.parametrize(
    "finish,status,count", [("length", 200, 2), ("content_filter", 200, 1), ("stop", 429, 1)]
)
def test_retry_only_bounded_output_length(tmp_path, monkeypatch, finish, status, count):
    key = tmp_path / "key"
    key.write_text("test-key")
    key.chmod(0o600)
    monkeypatch.setattr(settings, "deepseek_api_key_file", key)
    budgets = []

    def handler(req):
        payload = json.loads(req.content)
        budgets.append(payload["max_tokens"])
        body = envelope("{}", finish)
        body["usage"]["completion_tokens"] = payload["max_tokens"]
        return httpx.Response(status, json=body)

    connect(monkeypatch, handler)
    source = {"processing": {"mode": "direct", "max_tokens": 32768, "retry_max_tokens": 65536}}
    with pytest.raises(GenerationFailure):
        pg.run_pipeline(make_task(source), tmp_path, call_deepseek)
    assert budgets == [32768, 65536][:count]
    log = json.loads((tmp_path / "execution.json").read_text())
    assert len(log["calls"]) == count
    if status == 200:
        assert log["usage"]["output_tokens"] == sum(budgets)
    assert not (tmp_path / "response.json").exists()


def test_postgres_same_batch_submitted_concurrently(pipeline, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    import threading
    from app.collection_api import BatchInput, batch_generate
    from app import collection_api
    from app.models import Member

    _, sessions, members, _ = pipeline
    if sessions.kw["bind"].dialect.name != "postgresql":
        pytest.skip("Requires PostgreSQL conflict and row locks")
    monkeypatch.setattr(collection_api, "dispatch_run", lambda _: True)
    ids = discover(pipeline, monkeypatch)
    import_items(pipeline, monkeypatch)
    from app import collection_worker

    monkeypatch.setattr(settings, "generation_enabled", False)
    collection_worker.reconcile()
    monkeypatch.setattr(settings, "generation_enabled", True)
    barrier = threading.Barrier(2)
    body = BatchInput(request_key="concurrent-batch-01", item_ids=ids)

    def submit():
        with sessions() as db:
            member = db.get(Member, members["admin"])
            barrier.wait(timeout=10)
            return batch_generate(body, member, db)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        results = [future.result(timeout=15) for future in futures]
    assert sorted(r["reused"] for r in results) == [False, True]
    assert all(r["items"][0]["status"] == "generating" for r in results)
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(GenerationTask)) == 1


def test_length_retry_success_retains_both_call_usages(tmp_path, monkeypatch):
    key = tmp_path / "key"
    key.write_text("test-key")
    key.chmod(0o600)
    monkeypatch.setattr(settings, "deepseek_api_key_file", key)
    calls = []

    def handler(req):
        payload = json.loads(req.content)
        calls.append(payload["max_tokens"])
        body = envelope('{"ok":true}', "length" if len(calls) == 1 else "stop")
        body["usage"]["completion_tokens"] = payload["max_tokens"] if len(calls) == 1 else 100
        return httpx.Response(200, json=body)

    connect(monkeypatch, handler)
    task = make_task({"processing": {"mode": "direct", "max_tokens": 32768, "retry_max_tokens": 65536}})
    raw, used = pg.run_pipeline(task, tmp_path, call_deepseek)
    assert raw == {"ok": True} and used["output_tokens"] == 32868
    assert calls == [32768, 65536]


def test_pdf_typography_alignment_keeps_exact_original_and_numbers():
    from app.generation import GeneratedEvidence, align_evidence

    blocks = {"p1": {"text": "The classiﬁca-\ntion accuracy is 0.81 in the experiment."}}
    evidence = GeneratedEvidence(
        key="e1", block_id="p1", quote="The classification accuracy is 0.81", claim="x", conditions=""
    )
    align_evidence(evidence, blocks)
    assert evidence.quote == "The classiﬁca-\ntion accuracy is 0.81"
    changed = GeneratedEvidence(
        key="e1", block_id="p1", quote="The classification accuracy is 0.91", claim="x", conditions=""
    )
    align_evidence(changed, blocks)
    assert changed.quote not in blocks["p1"]["text"]


def test_manual_segment_retry_feedback_preserves_completed_sections(tmp_path):
    task = make_task(task_source())
    one, two = tmp_path / "1", tmp_path / "2"
    one.mkdir()
    two.mkdir()
    calls = []

    def provider(directory, *args):
        stage = directory.parent.name
        calls.append((directory.parent.parent.name, stage))
        if stage == "synthesis":
            return {"final": True}, {}
        prompt = (directory / "prompt.txt").read_text()
        source = json.loads(prompt[prompt.index('{\n  "title"') :])
        block = source["blocks"][0]
        invalid = directory.parent.parent.name == "1" and stage == "section-2"
        if directory.parent.parent.name == "2" and stage == "section-2":
            assert "<rejected_excerpts>" in prompt and "不得补写" in prompt
        raw = {
            "overview": "本段证据",
            "evidence": [
                {
                    "key": "e1",
                    "block_id": block["id"],
                    "quote": "invented label | 0.91" if invalid else block["text"][:25],
                    "claim": "本段报告的事实",
                    "conditions": "",
                }
            ],
            "limitations": [],
        }
        (directory / "response.json").write_text(json.dumps(raw))
        return raw, {}

    with pytest.raises(GenerationFailure, match="分段证据"):
        pg.run_pipeline(task, one, provider)
    raw, _ = pg.run_pipeline(task, two, provider)
    assert raw == {"final": True}
    assert ("2", "section-1") not in calls
    assert calls.count(("2", "section-2")) == 1
    coverage = json.loads((two / "coverage.json").read_text())["sections"]
    assert coverage[0]["reused"] is True
    assert len(coverage) == len(pg.split_source(task.source_snapshot))


@pytest.mark.parametrize("mode", ["direct", "sections"])
def test_final_manual_retry_explains_rejected_quote_without_loosening_validation(tmp_path, mode):
    from app import generation
    from test_generation import output

    source = task_source()
    source["processing"]["mode"] = mode
    source["blocks"] = [
        {"id": f"b{i}", "text": f"Measured result {i} is 0.81 (test only)."} for i in range(3)
    ]
    task = make_task(source)
    raw = output(source)
    raw["content"].update(source_date=None, category="timeseries", publisher="arXiv")
    raw["evidence"][0]["quote"] = "Measured result 0 is 0.91 (test only)."
    first, second = tmp_path / "1", tmp_path / "2"
    first.mkdir()
    second.mkdir()
    (first / "response.json").write_text(json.dumps(raw))
    with pytest.raises(GenerationFailure, match="摘录"):
        generation.validate_result(raw, source)
    calls = []

    def provider(directory, *args):
        stage = directory.parent.name
        calls.append(stage)
        prompt = (directory / "prompt.txt").read_text()
        if stage.startswith("section-"):
            part = json.loads(prompt[prompt.index('{\n  "title"') :])
            block = part["blocks"][0]
            return {
                "overview": "测试",
                "evidence": [
                    {
                        "key": "e1",
                        "block_id": block["id"],
                        "quote": block["text"],
                        "claim": "结果",
                        "conditions": "",
                    }
                ],
                "limitations": [],
            }, {}
        assert "<rejected_excerpts>" in prompt and "0.91" in prompt
        assert '"block_id": "b1"' not in prompt.split("</rejected_excerpts>")[0]
        # Still-invalid output remains invalid after the retry, rather than being repaired by code.
        return raw, {}

    result, _ = pg.run_pipeline(task, second, provider)
    assert calls.count("article" if mode == "direct" else "synthesis") == 1
    with pytest.raises(GenerationFailure, match="摘录"):
        generation.validate_result(result, source)
    assert json.loads((first / "response.json").read_text()) == raw


def test_schema_retry_reports_exact_paths_without_accepting_extra_fields(tmp_path):
    from app.paper_generation import article_retry_feedback
    from pydantic import ValidationError

    previous = tmp_path / "1"
    current = tmp_path / "2"
    previous.mkdir()
    current.mkdir()
    raw = {"content": {"reading": {"lead_extra": "not allowed"}}}
    (previous / "response.json").write_text(json.dumps(raw))
    result = article_retry_feedback(current, {})
    assert "<schema_errors>" in result
    assert "content.reading.lead_extra" in result
    assert "extra_forbidden" in result
    with pytest.raises(ValidationError):
        pg.generation.GeneratedArticle.model_validate(raw)


def test_manual_retry_reports_json_error_before_response_file_exists(tmp_path):
    previous = tmp_path / "1" / "article" / "call-1"
    previous.mkdir(parents=True)
    current = tmp_path / "2"
    current.mkdir()
    (previous / "provider-content.txt").write_text('{"content":{"sections":[{"title":"A"},]}}')
    feedback = pg.article_retry_feedback(current, {"articles": []})
    assert "<invalid_json_excerpt>" in feedback and "第1行" in feedback
    assert "上次输出不是合法 JSON" in feedback
