import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import util
import json
from pathlib import Path
from threading import Thread
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi.encoders import jsonable_encoder
import pytest

from app.reader_snapshot import build_snapshot
from conftest import full_content, sign_in
from test_digests import create, execute, published  # noqa: F401


spec = util.spec_from_file_location(
    "reader_replica", Path(__file__).resolve().parents[2] / "deploy/gateway/reader_replica.py"
)
replica = util.module_from_spec(spec)
spec.loader.exec_module(replica)


def test_article_search_matches_visible_text_on_origin_and_format_one_replica(parsed):
    client, sessions, _, _, evidence = parsed
    content = full_content(evidence["id"])
    content["title"] = "转速匹配振动监测"
    content["publisher"] = "IEC 试验室"
    content["summary"]["insight"] = "适用于健康参考初筛"
    content["reading"]["blocks"].extend(
        [
            {"type": "list", "items": ["单独记录设备工况"], "evidence_ids": [evidence["id"]]},
            {
                "type": "table",
                "headers": ["参考范围"],
                "rows": [["测试样品批次"]],
                "evidence_ids": [evidence["id"]],
            },
        ]
    )
    created = client.post("/api/admin/articles", json={"event_key": "reader-search", "content": content})
    created.raise_for_status()
    article = created.json()
    route = "/api/admin/articles/" + article["id"]
    response = client.post(
        route + "/publish", json={"expected_revision": article["revision"], "evidence_reviewed": True}
    )
    assert response.is_success, response.text
    published_article = client.get(route).json()
    draft = dict(published_article["content"], title="draft-only-search-marker")
    response = client.put(route, json={"expected_revision": published_article["revision"], "content": draft})
    assert response.is_success, response.text

    with sessions() as db:
        snapshot = jsonable_encoder(build_snapshot(db))
    assert snapshot["format"] == 1
    status, _ = replica.public_result({**snapshot, "archive_search": True}, "/api/reader/articles?q=IEC")
    assert status == 418
    client.post("/api/auth/logout").raise_for_status()
    queries = {
        "转速匹配振动监测": 1,
        " iec ": 1,
        "健康参考初筛": 1,
        "400 Hz": 1,
        "设备工况": 1,
        "参考范围": 1,
        "样品批次": 1,
        "振动与 PHM": 1,
        "ANOMALY DETECTION": 1,
        "title": 0,
        "publisher": 0,
        "paragraph": 0,
        "evidence_ids": 0,
        evidence["id"]: 0,
        "draft-only-search-marker": 0,
    }
    for username in (None, "reader"):
        if username:
            sign_in(client, username)
        for term, total in queries.items():
            path = "/api/reader/articles?" + urlencode({"q": term})
            response = client.get(path)
            response.raise_for_status()
            status, result = replica.public_result(snapshot, path)
            assert status == 200
            assert response.json() == result
            assert result["total"] == total, term
        for direction, total in {"timeseries": 1, "software": 0, "agent": 0, "cases": 0}.items():
            path = "/api/reader/articles?direction=" + direction
            status, result = replica.public_result(snapshot, path)
            assert (status, result) == (200, client.get(path).json())
            assert result["total"] == total
    # 副本不认识的方向交给源站处理，源站拒绝。
    assert replica.public_result(snapshot, "/api/reader/articles?direction=other")[0] == 418
    assert client.get("/api/reader/articles?direction=other").status_code == 422


def test_public_export_contains_only_visible_versions_and_removes_withdrawn_sources(published, monkeypatch):  # noqa: F811
    client, sessions, _, aid, _ = published
    issue = create(published)
    execute(published, issue, monkeypatch)
    route = "/api/admin/digests/" + issue["id"]
    issue = client.get(route).json()
    client.post(
        route + "/publish", json={"expected_revision": issue["revision"], "evidence_reviewed": True}
    ).raise_for_status()
    article = client.get("/api/admin/articles/" + aid).json()
    draft = dict(article["content"], title="draft-only-marker")
    article = client.put(
        "/api/admin/articles/" + aid, json={"expected_revision": article["revision"], "content": draft}
    ).json()
    sign_in(client, "reader")
    client.put(
        "/api/reader/articles/" + aid + "/state", json={"favorite": True, "read": True}
    ).raise_for_status()
    with sessions() as db:
        data = jsonable_encoder(build_snapshot(db))
    assert "draft-only-marker" not in json.dumps(data)
    empty = {**data, "articles": [], "digests": [], "digest_cards": [], "topics": []}
    for new_path in (
        "/api/reader/articles/" + aid,
        "/api/digests/" + issue["id"],
        "/api/reader/topics/field:phm",
    ):
        assert replica.public_result(empty, new_path)[0] == 418
        assert client.get(new_path).status_code == 200
    assert data["overview"]["favorites"] == data["overview"]["history"] == 0
    assert data["articles"][0]["detail"]["version"] == 1
    assert data["digests"][0]["id"] == issue["id"]
    assert not ({"excluded", "versions", "task", "automatic_publication"} & set(data["digests"][0]))
    for path in (
        "/api/reader/articles?collection=favorites",
        "/api/reader/notifications",
        "/api/reader/topics?followed=true",
        "/api/admin/overview",
    ):
        assert replica.public_result(data, path)[0] == 418
    sign_in(client)
    client.post(
        "/api/admin/articles/" + aid + "/withdraw", json={"expected_revision": article["revision"]}
    ).raise_for_status()
    with sessions() as db:
        next_data = jsonable_encoder(build_snapshot(db))
    assert not next_data["assets"]
    assert not next_data["digest_cards"]
    for path in ("/api/reader/articles/" + aid, "/api/digests/" + issue["id"]):
        assert replica.public_result(next_data, path)[0] == 418
        assert client.get(path).status_code == 404


class Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        body, tag = self.server.body, self.server.tag
        unchanged = self.headers.get("If-None-Match") == tag
        self.send_response(304 if unchanged else 200)
        self.send_header("ETag", tag)
        self.send_header("X-Intel-Snapshot-At", str(self.server.stamp))
        self.end_headers()
        if not unchanged:
            self.wfile.write(body)

    def log_message(self, *_args):
        pass


def serve(server):
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return "http://127.0.0.1:" + str(server.server_port)


def test_cloud_disconnect_corruption_expiry_and_recovery(env, tmp_path):
    with env[1]() as db:
        data = jsonable_encoder(build_snapshot(db))
    root = tmp_path / "cloud"
    raw = gzip.compress(json.dumps(data).encode())
    with HTTPServer(("127.0.0.1", 0), Origin) as origin, replica.ReaderServer(0, root) as cloud:
        origin.body = raw
        origin.stamp = int(time.time()) - 8
        origin.tag = '"' + hashlib.sha256(raw).hexdigest() + '"'
        remote = serve(origin)
        visible = serve(cloud) + "/api/reader/overview"
        try:
            replica.refresh(root, remote)
            with urlopen(visible) as resp:
                assert json.load(resp) == data["overview"]
                assert int(resp.headers["X-Intel-Snapshot-At"]) == origin.stamp
            for name in ("Cookie", "Authorization", "X-CSRF-Token"):
                with pytest.raises(HTTPError) as failure:
                    urlopen(Request(visible, headers={name: "test"}))
                assert failure.value.code == 418
            origin.stamp += 1
            sha, stamp = replica.refresh(root, remote)
            assert stamp == origin.stamp
            (root / (sha + ".gz")).write_bytes(b"broken local file")
            replica.refresh(root, remote)
            assert (root / (sha + ".gz")).read_bytes() == raw
            origin.body, origin.tag = b"broken", '"broken"'
            with pytest.raises(ValueError):
                replica.refresh(root, remote)
            assert replica.meta(root) == {"sha": sha, "checked_at": stamp}
            origin.shutdown()
            origin.server_close()
            with pytest.raises(URLError):
                replica.refresh(root, remote)
            assert json.load(urlopen(visible)) == data["overview"]
            # Expiry uses the time the source checked public visibility.
            pointer = {"sha": sha, "checked_at": int(time.time()) - replica.MAX_AGE}
            replica.atomic(root / "current.json", json.dumps(pointer).encode())
            with pytest.raises(HTTPError) as failure:
                urlopen(visible)
            assert failure.value.code == 503
            with HTTPServer(("127.0.0.1", 0), Origin) as recovered:
                recovered.body = raw
                recovered.tag = '"' + sha + '"'
                recovered.stamp = int(time.time())
                try:
                    replica.refresh(root, serve(recovered))
                    assert json.load(urlopen(visible)) == data["overview"]
                finally:
                    recovered.shutdown()
        finally:
            origin.shutdown()
            cloud.shutdown()
