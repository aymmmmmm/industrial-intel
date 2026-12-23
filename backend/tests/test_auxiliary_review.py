from copy import deepcopy
from datetime import timedelta
import pytest
from sqlalchemy import select
from app import auxiliary_review as aux
from app.config import settings
from app.models import (
    Article,
    ArticleVersion,
    EditorialReviewTask,
    Evidence,
    GenerationTask,
    PublicationReview,
    now,
)
from app.codex_provider import GenerationFailure
from conftest import full_content, sign_in


def setup_article(parsed, monkeypatch):
    client, sessions, ids, document, evidence = parsed
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(aux, "dispatch", lambda _: True)
    result = client.post(
        "/api/admin/articles", json={"event_key": "aux-test", "content": full_content(evidence["id"])}
    )
    assert result.status_code == 201
    return result.json(), client, sessions, ids, document


def test_version_bound_idempotent_authorization(parsed, monkeypatch):
    a, c, sessions, ids, _ = setup_article(parsed, monkeypatch)
    with sessions() as db:
        for evidence in db.scalars(select(Evidence)):
            evidence.nature = "vendor"
        db.commit()
    url = f"/api/admin/articles/{a['id']}/auxiliary-reviews"
    first = c.post(url, json={"expected_revision": a["revision"]})
    assert first.status_code == 202
    assert c.post(url, json={"expected_revision": a["revision"]}).json()["id"] == first.json()["id"]
    with sessions() as db:
        source = db.get(EditorialReviewTask, first.json()["id"]).source_snapshot
        assert source["documents"][0]["nature"] == "vendor"
        article = db.get(Article, a["id"])
        assert article.status == "draft" and article.published_version is None
        assert not db.get(PublicationReview, article.id)
        v = db.scalar(select(ArticleVersion).where(ArticleVersion.article_id == article.id))
        db.add(ArticleVersion(article_id=article.id, number=2, content=v.content, author_id=ids["admin"]))
        db.commit()
    assert c.get(url).json()["items"][0]["stale"]
    sign_in(c, "reader")
    assert c.get(url).status_code == 403


def test_strict_claim_and_continuous_source(parsed, monkeypatch):
    a, c, sessions, _, doc = setup_article(parsed, monkeypatch)
    t = c.post(
        f"/api/admin/articles/{a['id']}/auxiliary-reviews", json={"expected_revision": a["revision"]}
    ).json()
    with sessions() as db:
        source = db.get(EditorialReviewTask, t["id"]).source_snapshot
    raw = {
        "summary": "需核对条件",
        "reviewed_documents": [doc["id"]],
        "issues": [
            {
                "severity": "warning",
                "section": "insight",
                "claim": a["content"]["insight"]["lead"],
                "explanation": "测试",
                "suggested_change": "保留少量试件限制",
                "evidence": [
                    {
                        "document_version_id": doc["id"],
                        "block_id": doc["blocks"][1]["id"],
                        "quote": doc["blocks"][1]["text"],
                    }
                ],
            }
        ],
    }
    assert aux.validate_result(raw, source)["issues"]
    bad = deepcopy(raw)
    bad["issues"][0]["evidence"][0]["quote"] = "invented source statement"
    with pytest.raises(GenerationFailure, match="连续摘录"):
        aux.validate_result(bad, source)
    bad = deepcopy(raw)
    bad["issues"][0]["claim"] = "not in article"
    with pytest.raises(GenerationFailure, match="原句"):
        aux.validate_result(bad, source)
    bad = deepcopy(raw)
    bad["reviewed_documents"] = ["missing"]
    with pytest.raises(GenerationFailure, match="覆盖"):
        aux.validate_result(bad, source)


def test_worker_never_approves_or_repeats_model(parsed, monkeypatch):
    a, c, sessions, _, doc = setup_article(parsed, monkeypatch)
    url = f"/api/admin/articles/{a['id']}/auxiliary-reviews"
    t = c.post(url, json={"expected_revision": a["revision"]}).json()
    calls = []

    def model(*args):
        calls.append(args)
        prompt = (args[1] / "prompt.txt").read_text()
        assert doc["id"] in prompt
        for block in doc["blocks"]:
            assert block["text"] in prompt
        assert a["content"]["reading"]["lead"] in prompt
        return {"summary": "原文未见阻断问题，需人工审核", "reviewed_documents": [doc["id"]], "issues": []}, {
            "input_tokens": 10
        }

    monkeypatch.setattr("app.model_provider.run_codex", model)
    aux.run_review.run(t["id"])
    aux.run_review.run(t["id"])
    assert len(calls) == 1
    with sessions() as db:
        assert db.get(EditorialReviewTask, t["id"]).status == "succeeded"
        assert db.get(Article, a["id"]).status == "draft"
        assert not db.get(PublicationReview, a["id"])
    assert c.post(url, json={"expected_revision": a["revision"], "retry": True}).status_code == 409


def test_failed_calls_require_bounded_manual_retry(parsed, monkeypatch):
    a, c, sessions, _, _ = setup_article(parsed, monkeypatch)
    url = f"/api/admin/articles/{a['id']}/auxiliary-reviews"
    t = c.post(url, json={"expected_revision": a["revision"]}).json()

    def failure(*args):
        raise GenerationFailure("invalid_quote", "invalid")

    monkeypatch.setattr("app.model_provider.run_codex", failure)
    aux.run_review.run(t["id"])
    assert c.post(url, json={"expected_revision": a["revision"], "retry": True}).status_code == 202
    aux.run_review.run(t["id"])
    assert c.post(url, json={"expected_revision": a["revision"], "retry": True}).status_code == 409
    with sessions() as db:
        assert db.get(EditorialReviewTask, t["id"]).attempts == 2


def test_oversized_source_does_not_use_abstract(parsed, monkeypatch):
    a, c, _, _, _ = setup_article(parsed, monkeypatch)
    monkeypatch.setattr(settings, "generation_max_source_chars", 100)
    r = c.post(f"/api/admin/articles/{a['id']}/auxiliary-reviews", json={"expected_revision": a["revision"]})
    assert r.status_code == 422


def test_auto_only_new_generated_unreviewed_drafts(parsed, monkeypatch):
    a, c, sessions, ids, doc = setup_article(parsed, monkeypatch)
    monkeypatch.setattr(settings, "editorial_review_enabled", True)
    monkeypatch.setattr(settings, "editorial_review_start_at", now() - timedelta(minutes=1))
    with sessions() as db:
        db.add(
            GenerationTask(
                document_version_id=doc["id"],
                requested_by=ids["admin"],
                request_key="auto-review",
                status="succeeded",
                model="test",
                reasoning_effort="low",
                prompt_version="test",
                source_hash="0" * 64,
                source_snapshot={},
                prompt_hash="0" * 64,
                prompt="",
                output_schema={},
                article_id=a["id"],
                finished_at=now() - timedelta(days=1),
            )
        )
        db.commit()
    assert aux.review_tick.run()["dispatched"] == 0
    with sessions() as db:
        t = db.scalar(select(GenerationTask))
        t.finished_at = now()
        db.commit()
    assert aux.review_tick.run()["dispatched"] == 1
    aux.review_tick.run()
    with sessions() as db:
        assert len(list(db.scalars(select(EditorialReviewTask)))) == 1


def test_model_result_rejects_fake_evidence_and_retains_usage(parsed, monkeypatch):
    a, c, sessions, _, doc = setup_article(parsed, monkeypatch)
    t = c.post(
        f"/api/admin/articles/{a['id']}/auxiliary-reviews", json={"expected_revision": a["revision"]}
    ).json()

    def model(*args):
        return {
            "summary": "问题",
            "reviewed_documents": [doc["id"]],
            "issues": [
                {
                    "severity": "blocking",
                    "section": "reading",
                    "claim": a["content"]["reading"]["lead"],
                    "explanation": "测试",
                    "suggested_change": "测试",
                    "evidence": [
                        {
                            "document_version_id": doc["id"],
                            "block_id": doc["blocks"][0]["id"],
                            "quote": "fabrication",
                        }
                    ],
                }
            ],
        }, {"input_tokens": 123}

    monkeypatch.setattr("app.model_provider.run_codex", model)
    aux.run_review.run(t["id"])
    with sessions() as db:
        row = db.get(EditorialReviewTask, t["id"])
        assert (
            row.status == "failed" and row.error_code == "invalid_quote" and row.usage["input_tokens"] == 123
        )
        assert db.get(Article, a["id"]).status == "draft"


def test_fulltext_review_uses_paper_budget_and_same_model(parsed, monkeypatch):
    a, c, sessions, _, doc = setup_article(parsed, monkeypatch)
    monkeypatch.setattr(settings, "generation_provider", "deepseek")
    t = c.post(
        f"/api/admin/articles/{a['id']}/auxiliary-reviews", json={"expected_revision": a["revision"]}
    ).json()
    with sessions() as db:
        task = db.get(EditorialReviewTask, t["id"])
        snapshot = deepcopy(task.source_snapshot)
        snapshot["documents"][0]["coverage"] = "fulltext"
        task.source_snapshot = snapshot
        db.commit()

    def model(directory, model, effort, timeout, key, budget):
        assert model == settings.deepseek_model and effort == settings.deepseek_reasoning_effort
        assert budget == settings.paper_output_tokens
        assert "<source_json>" in (directory / "prompt.txt").read_text()
        return {"summary": "测试", "reviewed_documents": [doc["id"]], "issues": []}, {}

    monkeypatch.setattr("app.model_provider.run_deepseek", model)
    aux.run_review.run(t["id"])
    with sessions() as db:
        assert db.get(EditorialReviewTask, t["id"]).status == "succeeded"
