from copy import deepcopy
import json

import pytest

from app import content_recovery, generation, worker
from app.codex_provider import GenerationFailure
from app.config import settings
from app.models import DocumentVersion, Evidence, GenerationTask
from test_generation import output, request


@pytest.mark.parametrize("quote", ["See Appendix H.", "See Appendix I."])
def test_replay_failed_quote_requires_exact_original_span(parsed, monkeypatch, quote):
    client, sessions, _, document, _ = parsed
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: True)
    original = "See Appendix H ."
    blocks = deepcopy(document["blocks"])
    blocks[0] = {**blocks[0], "kind": "paragraph", "text": original}
    with sessions() as db:
        db.get(DocumentVersion, document["id"]).blocks = blocks
        db.commit()
    body = output({**document, "blocks": blocks})
    body["evidence"][0]["quote"] = quote
    task_id = client.post("/api/admin/generations", json=request(document)).raise_for_status().json()["id"]
    with sessions() as db:
        task = db.get(GenerationTask, task_id)
        task.status, task.error_code, task.attempts = "failed", "invalid_quote", 1
        directory = generation.prepare_run(task)
        (directory / "response.json").write_text(json.dumps(body))
        db.commit()
        if quote == "See Appendix I.":
            with pytest.raises(GenerationFailure) as rejected:
                content_recovery.replay_saved_article(db, task_id)
            assert rejected.value.code == "invalid_quote"
            assert task.article_id is None and task.status == "failed"
            return

        article = content_recovery.replay_saved_article(db, task_id)
        db.commit()
        assert article.status == "draft" and article.published_version is None
        assert task.validation["saved_output_replayed"] is True
        assert task.validation["evidence_alignment"][0]["whitespace_restored"] is True
        version = content_recovery.content.latest_version(db, article)
        evidence = db.get(Evidence, version.content["reading"]["blocks"][0]["evidence_ids"][0])
        assert evidence.quote == original
        assert content_recovery.replay_saved_article(db, task_id).id == article.id
