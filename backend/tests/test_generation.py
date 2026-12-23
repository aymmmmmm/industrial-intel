import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import generation, worker
from app.codex_provider import GenerationFailure, command_line, run_codex
from app.config import settings
from app.models import Article, Evidence, GenerationTask, now
from conftest import full_content, sign_in


@pytest.fixture
def ready(parsed, monkeypatch):
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: True)
    return parsed


def request(document, key="generate-test-001"):
    return {
        "document_version_id": document["id"],
        "category": "phm",
        "publisher": "测试期刊",
        "nature": "paper",
        "request_key": key,
    }


def output(document):
    content = full_content("e1")
    evidence = []
    for index, block in enumerate(document["blocks"][:3], 1):
        evidence.append(
            {
                "key": f"e{index}",
                "block_id": block["id"],
                "quote": block["text"],
                "claim": "原文事实",
                "conditions": "测试样本",
            }
        )
    content["reading"]["blocks"][0]["evidence_ids"] = ["e1", "e2", "e3"]
    content["insight"]["blocks"][0]["evidence_ids"] = ["e2"]
    return {"content": content, "evidence": evidence, "warnings": ["仅有少量试件"]}


def test_morning_marker_decodes_legacy_pdf_snapshot_with_nul(ready, monkeypatch):
    client, sessions, _, document, _ = ready
    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: (output(document), None))
    task_id = client.post("/api/admin/generations", json=request(document)).json()["id"]
    worker.generate_article.run(task_id)
    with sessions() as db:
        task = db.get(GenerationTask, task_id)
        assert task.article_id
        source = {**task.source_snapshot, "blocks": [{"text": "Legacy PDF\x00"}]}
        task.source_snapshot = source
        db.commit()
        assert not generation.is_morning_fallback(db, task.article_id, {})
        task.source_snapshot = {**source, "morning_fallback": "相近主题"}
        db.commit()
        assert generation.morning_fallback_reason(db, task.article_id) == "相近主题"


def test_generate_draft_and_duplicate_delivery(ready, monkeypatch):
    client, sessions, ids, document, _ = ready
    calls = []

    def provider(binary, directory, model, effort, timeout):
        calls.append((model, effort))
        assert (directory / "source.json").is_file()
        return output(document), {"input_tokens": 100, "output_tokens": 200}

    monkeypatch.setattr("app.model_provider.run_codex", provider)
    result = client.post("/api/admin/generations", json=request(document))
    assert result.status_code == 202
    task = result.json()
    assert client.post("/api/admin/generations", json=request(document)).json()["id"] == task["id"]
    assert client.post("/api/admin/generations", json=request(document, "different-key")).status_code == 409
    worker.generate_article.run(task["id"])
    worker.generate_article.run(task["id"])
    assert calls == [("gpt-6.1-sol", "medium")]
    result = client.get(f"/api/admin/generations/{task['id']}").json()
    assert result["status"] == "succeeded" and result["attempts"] == 1
    assert result["usage"]["output_tokens"] == 200
    assert result["validation"]["semantic_reviewed"] is False
    article = client.get(f"/api/admin/articles/{result['article_id']}").json()
    assert article["status"] == "draft" and article["published_version"] is None
    assert len(article["sources"]) == 3
    assert client.post(f"/api/admin/generations/{task['id']}/retry").status_code == 409
    assert client.get(f"/api/articles/{article['id']}").status_code == 404
    client.post("/api/auth/logout")
    sign_in(client, "reader")
    assert client.get("/api/admin/generations").status_code == 403
    assert client.post("/api/admin/generations", json=request(document)).status_code == 403


@pytest.mark.parametrize(
    "mutation, code",
    [
        ("quote", "invalid_quote"),
        ("reference", "invalid_reference"),
        ("date", "metadata_mismatch"),
        ("keys", "duplicate_evidence"),
        ("empty", "invalid_article"),
        ("insight", "missing_reference"),
    ],
)
def test_invalid_generation_rolls_back_all_content(ready, monkeypatch, mutation, code):
    client, sessions, _, document, _ = ready
    raw = output(document)
    if mutation == "quote":
        raw["evidence"][0]["quote"] = "hallucinated quotation"
    if mutation == "reference":
        raw["content"]["reading"]["blocks"][0]["evidence_ids"] = ["unknown"]
    if mutation == "date":
        raw["content"]["source_date"] = "2026-11-03"
    if mutation == "keys":
        raw["evidence"][1]["key"] = "e1"
    if mutation == "empty":
        raw["content"]["summary"]["reading"] = ""
    if mutation == "insight":
        raw["content"]["insight"]["blocks"][0]["evidence_ids"] = []
    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: (raw, None))
    task = client.post("/api/admin/generations", json=request(document)).json()
    with sessions() as db:
        before = db.scalar(select(func.count()).select_from(Evidence))
    worker.generate_article.run(task["id"])
    result = client.get(f"/api/admin/generations/{task['id']}").json()
    assert result["status"] == "failed" and result["error_code"] == code
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Article)) == 0
        assert db.scalar(select(func.count()).select_from(Evidence)) == before


@pytest.mark.parametrize("case", ["optional_diagram", "unused_evidence", "invalid_quote", "too_few_evidence"])
def test_generation_only_recovers_output_that_still_meets_article_and_evidence_checks(
    ready, monkeypatch, case
):
    client, sessions, _, document, _ = ready
    raw = output(document)
    if case in {"optional_diagram", "invalid_quote"}:
        raw["content"]["reading"]["diagram"] = {
            "kind": "flow",
            "title": "状态分析",
            "caption": "适用于原文工况",
            "alt": "读取数据后计算，再形成判断。",
            "nodes": [
                {"id": f"n{index}", "label": label, "evidence_ids": ["e1"]}
                for index, label in enumerate(("数据", "计算", "判断"), 1)
            ],
            "edges": [
                {"from": start, "to": end, "label": "传入", "basis": "reported", "evidence_ids": ["e1"]}
                for start, end in (("n1", "n2"), ("n2", "n3"), ("n3", "n1"))
            ],
        }
    if case == "invalid_quote":
        raw["evidence"][0]["quote"] = "不存在的事实摘录"
    elif case == "unused_evidence":
        raw["evidence"].append({**raw["evidence"][0], "key": "unused"})
    elif case == "too_few_evidence":
        raw["content"]["reading"]["blocks"][0]["evidence_ids"].remove("e3")

    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: (raw, None))
    task = client.post("/api/admin/generations", json=request(document)).json()
    worker.generate_article.run(task["id"])
    result = client.get(f"/api/admin/generations/{task['id']}").json()
    if case in {"invalid_quote", "too_few_evidence"}:
        expected_error = "invalid_quote" if case == "invalid_quote" else "invalid_reference"
        assert result["status"] == "failed" and result["error_code"] == expected_error
        with sessions() as db:
            assert db.scalar(select(func.count()).select_from(Article)) == 0
        return

    assert result["status"] == "succeeded" and result["attempts"] == 1
    checks = result["validation"]
    assert not checks["errors"] and checks["semantic_reviewed"] is False
    if case == "optional_diagram":
        assert checks["local_recovery"] == {"omitted_diagram": "reading"}
        assert any("已省略" in warning for warning in checks["warnings"])
        assert raw["content"]["reading"]["diagram"] is not None
    else:
        assert checks["local_recovery"] == {"omitted_evidence_keys": ["unused"]}
        assert any("未被正文或图解引用" in warning for warning in checks["warnings"])
        assert len(raw["evidence"]) == 4
    article = client.get(f"/api/admin/articles/{result['article_id']}").json()
    assert article["status"] == "draft" and article["published_version"] is None
    assert article["content"]["reading"]["diagram"] is None
    assert (
        article["content"]["reading"]["blocks"][0]["text"] == raw["content"]["reading"]["blocks"][0]["text"]
    )
    assert {source["quote"] for source in article["sources"]} == {
        evidence["quote"] for evidence in raw["evidence"]
    }
    assert len(article["sources"]) == 3


def test_failure_manual_retry_and_frozen_input(ready, monkeypatch):
    client, sessions, _, document, _ = ready
    calls = []

    def fail(*args):
        calls.append(1)
        raise GenerationFailure("timeout", "生成超时")

    monkeypatch.setattr("app.model_provider.run_codex", fail)
    task = client.post("/api/admin/generations", json=request(document)).json()
    for attempt in range(1, 4):
        worker.generate_article.run(task["id"])
        result = client.get(f"/api/admin/generations/{task['id']}").json()
        assert result["status"] == "failed" and result["attempts"] == attempt
        response = client.post(f"/api/admin/generations/{task['id']}/retry")
        assert response.status_code == (200 if attempt < 3 else 409)
        assert result["prompt_hash"] == task["prompt_hash"]
    assert len(calls) == 3


def test_dispatch_failure_recovery_and_disabled(ready, monkeypatch):
    client, sessions, _, document, _ = ready
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: False)
    task = client.post("/api/admin/generations", json=request(document)).json()
    assert task["status"] == "queued" and task["error"]
    with sessions() as db:
        row = db.get(GenerationTask, task["id"])
        row.status, row.started_at = "processing", now() - timedelta(hours=1)
        db.commit()
    assert worker.recover_generations() == 0
    assert client.get(f"/api/admin/generations/{task['id']}").json()["error_code"] == "interrupted"
    monkeypatch.setattr(settings, "generation_enabled", False)
    assert client.post(f"/api/admin/generations/{task['id']}/retry").status_code == 503


def test_no_overwrite_existing_article(ready, monkeypatch):
    client, sessions, _, document, evidence = ready
    task = client.post("/api/admin/generations", json=request(document)).json()
    created = client.post(
        "/api/admin/articles",
        json={"event_key": document["final_url"], "content": full_content(evidence["id"])},
    ).json()
    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: (output(document), None))
    worker.generate_article.run(task["id"])
    assert client.get(f"/api/admin/generations/{task['id']}").json()["error_code"] == "article_exists"
    assert client.get(f"/api/admin/articles/{created['id']}").json()["revision"] == 1


def test_schema_all_fields_required_and_input_limit(ready, monkeypatch):
    schema = generation.strict_schema()

    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert set(node["required"]) == set(node["properties"])
                assert node["additionalProperties"] is False
            for value in node.values():
                check(value)
        if isinstance(node, list):
            for value in node:
                check(value)

    check(schema)
    client, _, _, document, _ = ready
    monkeypatch.setattr(settings, "generation_max_source_chars", 10)
    assert client.post("/api/admin/generations", json=request(document)).status_code == 422


def test_provider_process_and_schema_paths(tmp_path):
    (tmp_path / "workspace").mkdir()
    (tmp_path / "prompt.txt").write_text("test source")
    (tmp_path / "schema.json").write_text("{}")
    script = tmp_path / "fake-codex"
    script.write_text("""#!/usr/bin/env python3
import json,sys,pathlib
sys.stdin.read()
pathlib.Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text('{"content": "ok"}')
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":12,"output_tokens":4}}))
""")
    script.chmod(0o700)
    result, usage = run_codex(str(script), tmp_path, "gpt-6.1-sol", "medium", 5)
    assert result == {"content": "ok"} and usage["output_tokens"] == 4
    command = command_line(str(script), tmp_path, "gpt-6.1-sol", "medium")
    assert "--ignore-user-config" in command and "features.shell_tool=false" in command
    assert not any("model_providers.openai." in arg for arg in command)


def test_provider_timeout(tmp_path):
    (tmp_path / "workspace").mkdir()
    (tmp_path / "prompt.txt").write_text("test")
    script = tmp_path / "fake-codex"
    script.write_text("#!/usr/bin/env python3\nimport sys,time\nsys.stdin.read()\ntime.sleep(10)\n")
    script.chmod(0o700)
    with pytest.raises(GenerationFailure) as exc:
        run_codex(str(script), tmp_path, "gpt-6.1-sol", "medium", 0.1)
    assert exc.value.code == "timeout"
    assert json.loads((tmp_path / "execution.json").read_text())["exit_code"] != 0


def test_failed_output_keeps_reported_usage(ready, monkeypatch):
    client, _, _, document, _ = ready

    def invalid_response(binary, directory, model, effort, timeout):
        (directory / "execution.json").write_text(
            json.dumps({"usage": {"input_tokens": 15, "output_tokens": 8}})
        )
        raise GenerationFailure("invalid_json", "输出无法解析")

    monkeypatch.setattr("app.model_provider.run_codex", invalid_response)
    task = client.post("/api/admin/generations", json=request(document)).json()
    worker.generate_article.run(task["id"])
    result = client.get(f"/api/admin/generations/{task['id']}").json()
    assert result["status"] == "failed"
    assert result["usage"] == {"input_tokens": 15, "output_tokens": 8}
    assert result["article_id"] is None
