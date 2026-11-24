from datetime import timedelta

from app import figure_worker, reader, reader_figures
from app.models import now
from conftest import full_content, sign_in
from test_diagrams import graph


def test_published_figure_lifecycle(parsed, monkeypatch, tmp_path):
    client, sessions, _, doc, evidence = parsed
    content = full_content(evidence["id"])
    content["reading"]["diagram"] = graph(evidence["id"])
    article = client.post("/api/admin/articles", json={"event_key": "picture", "content": content}).json()
    doc_id = doc["id"]
    key = "figure-1.png"
    png = tmp_path / key
    png.write_bytes(b"cached PNG")
    manifest = {"status": "missing", "images": [], "links": []}
    monkeypatch.setattr(figure_worker, "SessionLocal", sessions)
    monkeypatch.setattr(figure_worker, "read_document_images", lambda _: manifest)
    monkeypatch.setattr(reader_figures, "read_document_images", lambda _: manifest)
    monkeypatch.setattr(reader, "cached_image_path", lambda d, k: png if d == doc_id and k == key else None)

    def collect(document):
        assert document.id == doc_id
        manifest.update(
            revision=figure_worker.FIGURE_REVISION,
            status="ready",
            images=[
                {
                    "key": key,
                    "caption": "实验台测点",
                    "attribution": "测试作者",
                    "license": "CC BY 4.0",
                    "source_url": doc["final_url"],
                }
            ],
        )
        return manifest

    monkeypatch.setattr(figure_worker, "collect_document_images", collect)
    base = "/api/reader/articles/" + article["id"]
    url = f"{base}/images/{doc_id}/{key}"
    assert figure_worker.refresh_figures(10) == {}
    assert client.get(url).status_code == 404
    published = client.post(
        f"/api/admin/articles/{article['id']}/publish",
        json={"expected_revision": article["revision"], "evidence_reviewed": True},
    ).json()
    assert figure_worker.refresh_figures(10) == {"ready": 1}
    assert figure_worker.refresh_figures(10) == {}
    client.post("/api/auth/logout")
    body = client.get(base).json()
    assert body["version"] == published["version"] and body["content"] == published["content"]
    assert body["images"][0]["url"] == url
    card = client.get("/api/reader/articles").json()["items"][0]
    assert card["images"] == body["images"]
    assert card["diagram_preview"] == {"from": "数据", "to": "计算", "label": "传入"}
    assert client.get(url).headers["content-type"] == "image/png"
    assert client.get(url).content == png.read_bytes()
    assert client.get(f"{base}/images/unrelated/{key}").status_code == 404
    assert client.get(f"{base}/images/{doc_id}/unknown.png").status_code == 404
    sign_in(client)
    client.post(
        f"/api/admin/articles/{article['id']}/withdraw", json={"expected_revision": published["revision"]}
    )
    assert client.get(url).status_code == 404


def test_retry_only_when_due(parsed, monkeypatch):
    client, sessions, _, doc, evidence = parsed
    article = client.post(
        "/api/admin/articles", json={"event_key": "picture-retry", "content": full_content(evidence["id"])}
    ).json()
    client.post(
        f"/api/admin/articles/{article['id']}/publish",
        json={"expected_revision": article["revision"], "evidence_reviewed": True},
    )
    monkeypatch.setattr(figure_worker, "SessionLocal", sessions)
    state = {"status": "retry", "revision": figure_worker.FIGURE_REVISION, "checked_at": now().isoformat()}
    monkeypatch.setattr(figure_worker, "read_document_images", lambda _: state)
    assert not figure_worker.next_documents(10)
    state["checked_at"] = (now() - timedelta(hours=7)).isoformat()
    assert [d.id for d in figure_worker.next_documents(10)] == [doc["id"]]
