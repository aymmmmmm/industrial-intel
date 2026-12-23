from copy import deepcopy
import pytest
from pydantic import ValidationError
from app import worker
from app.schemas import Diagram, ArticleContent
from app.config import settings
from conftest import full_content
from test_generation import output, request


def graph(ref="e1"):
    return {
        "kind": "flow",
        "title": "状态分析",
        "caption": "适用于原文工况",
        "alt": "读取数据后计算，再形成判断。",
        "nodes": [
            {"id": f"n{i}", "label": label, "evidence_ids": [ref]}
            for i, label in enumerate(["数据", "计算", "判断"], 1)
        ],
        "edges": [
            {"from": f"n{i}", "to": f"n{i + 1}", "label": "传入", "basis": "reported", "evidence_ids": [ref]}
            for i in (1, 2)
        ],
    }


@pytest.mark.parametrize(
    "change", ["cycle", "unknown_node", "disconnected", "duplicate", "inference", "empty_ref", "blank_label"]
)
def test_bad_graph_is_rejected(change):
    g = graph()
    if change == "cycle":
        g["edges"].append({**g["edges"][0], "from": "n3", "to": "n1"})
    if change == "unknown_node":
        g["edges"][0]["to"] = "n99"
    if change == "disconnected":
        g["nodes"].append({"id": "n4", "label": "孤立", "evidence_ids": ["e1"]})
    if change == "duplicate":
        g["edges"].append(g["edges"][0])
    if change == "inference":
        g["edges"][0]["basis"] = "inference"
    if change == "empty_ref":
        g["nodes"][0]["evidence_ids"] = []
    if change == "blank_label":
        g["nodes"][0]["label"] = " "
    with pytest.raises(ValidationError):
        Diagram.model_validate(g)


def test_legacy_article_and_logic_serialization():
    c = ArticleContent.model_validate(full_content("e1"))
    assert c.reading.diagram is None
    g = graph()
    g["kind"] = "logic"
    g["edges"][0]["basis"] = "inference"
    assert Diagram.model_validate(g).model_dump()["edges"][0]["from"] == "n1"
    c = full_content("e1")
    c["reading"]["diagram"] = g
    c["insight"]["diagram"] = g
    with pytest.raises(ValidationError):
        ArticleContent.model_validate(c)


def test_generated_graph_maps_evidence_and_remains_private(parsed, monkeypatch):
    client, sessions, ids, document, _ = parsed
    monkeypatch.setattr(settings, "generation_enabled", True)
    monkeypatch.setattr(worker, "dispatch_generation", lambda _: True)
    raw = output(document)
    raw["content"]["reading"]["diagram"] = graph()
    monkeypatch.setattr("app.model_provider.run_codex", lambda *args: (raw, {}))
    task = client.post("/api/admin/generations", json=request(document)).json()
    worker.generate_article.run(task["id"])
    t = client.get("/api/admin/generations/" + task["id"]).json()
    assert t["status"] == "succeeded"
    a = client.get("/api/admin/articles/" + t["article_id"]).json()
    g = a["content"]["reading"]["diagram"]
    known = {e["id"] for e in a["sources"]}
    assert all(set(n["evidence_ids"]) <= known for n in g["nodes"] + g["edges"])
    assert "e1" not in g["nodes"][0]["evidence_ids"]
    assert client.get("/api/reader/articles/" + a["id"]).status_code == 404
    published = client.post(
        "/api/admin/articles/" + a["id"] + "/publish",
        json={"expected_revision": a["revision"], "evidence_reviewed": True},
    )
    assert published.status_code == 200
    a = published.json()
    original_graph = deepcopy(a["content"]["reading"]["diagram"])
    invalid = deepcopy(a["content"])
    invalid["reading"]["diagram"]["title"] = "Unreviewed replacement"
    invalid["reading"]["diagram"]["edges"][0]["evidence_ids"] = ["missing"]
    res = client.put(
        "/api/admin/articles/" + a["id"], json={"expected_revision": a["revision"], "content": invalid}
    )
    # Saving a draft can retain missing citations, but publishing must never accept them.
    if res.status_code == 200:
        a = res.json()
        pub = client.post(
            "/api/admin/articles/" + a["id"] + "/publish",
            json={"expected_revision": a["revision"], "evidence_reviewed": True},
        )
        assert pub.status_code == 422
    else:
        assert res.status_code == 422

    visible = client.get("/api/reader/articles/" + a["id"]).json()
    assert visible["content"]["reading"]["diagram"] == original_graph
