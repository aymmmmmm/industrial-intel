import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import login_throttle, worker
from app.auth import hash_password
from app.config import settings
from app.db import Base, get_db, make_engine
from app.main import app
from app.models import Member


@pytest.fixture
def env(tmp_path, monkeypatch):
    url = os.environ.get("INTEL_TEST_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    if not url.startswith("sqlite"):
        from sqlalchemy.engine import make_url

        assert make_url(url).database.endswith("_test"), (
            "Integration tests require a dedicated *_test database"
        )
    engine = make_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    login_throttle.reset()
    monkeypatch.setattr(settings, "data_dir", tmp_path / "files")
    monkeypatch.setattr(settings, "generation_provider", "codex")
    monkeypatch.setattr(settings, "editorial_review_enabled", False)
    monkeypatch.setattr(worker, "SessionLocal", sessions)
    monkeypatch.setattr(worker, "dispatch", lambda _: True)
    with sessions() as db:
        admin = Member(
            username="admin",
            display_name="测试管理员",
            role="admin",
            password_hash=hash_password("test-password-123"),
        )
        member = Member(
            username="reader",
            display_name="测试成员",
            role="member",
            password_hash=hash_password("test-password-123"),
        )
        db.add_all([admin, member])
        db.commit()
        ids = {"admin": admin.id, "reader": member.id}

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, sessions, ids
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture(autouse=True)
def predictable_dns(monkeypatch):
    monkeypatch.setattr(settings, "dns_mode", "system")


def sign_in(client, username="admin"):
    response = client.post("/api/auth/login", json={"username": username, "password": "test-password-123"})
    assert response.status_code == 200
    client.headers["x-csrf-token"] = response.json()["csrf_token"]
    return response.json()


@pytest.fixture
def admin(env):
    sign_in(env[0])
    return env


HTML = b"""<html><head><title>Speed-matched monitoring</title></head><body>
<nav>Navigation must be removed</nav><article><h1>Bearing study</h1>
<p>The study used 400 Hz sampling and tested three bearings under matching speed conditions.</p>
<table><tr><th>Condition</th><th>Result</th></tr><tr><td>157 rpm</td><td>1 of 3 tests detected</td></tr></table>
</article></body></html>"""


@pytest.fixture
def parsed(admin, monkeypatch):
    client, sessions, ids = admin
    monkeypatch.setattr(worker, "download", lambda url: (HTML, "text/html", url))
    task = client.post(
        "/api/admin/imports", json={"url": "https://source.example/paper", "request_key": "first-import"}
    ).json()
    worker.import_document.run(task["id"])
    task = client.get("/api/admin/imports").json()["items"][0]
    assert task["status"] == "succeeded"
    document = client.get(f"/api/admin/documents/{task['version_id']}").json()
    block = document["blocks"][1]
    evidence = client.post(
        "/api/admin/evidence",
        json={
            "document_version_id": document["id"],
            "block_id": block["id"],
            "quote": block["text"],
            "claim": "采样率为 400 Hz，按转速匹配参考。",
            "nature": "paper",
            "conditions": "少量试件",
        },
    )
    assert evidence.status_code == 201
    return client, sessions, ids, document, evidence.json()


def full_content(evidence_id):
    block = {
        "type": "paragraph",
        "text": "研究采用 400 Hz 采样，在转速匹配条件下检测部分缺陷。",
        "evidence_ids": [evidence_id],
    }
    return {
        "title": "低成本振动监测研究",
        "category": "phm",
        "publisher": "测试期刊",
        "source_date": None,
        "basis": "依据论文全文",
        "summary": {
            "reading": "转速匹配条件下识别部分缺陷。",
            "insight": "可用于异常筛查，现场有效性仍需验证。",
        },
        "reading": {"lead": "方法识别部分缺陷，但仍有漏检。", "blocks": [block]},
        "insight": {
            "lead": "适合初步筛查，不能直接用于寿命预测。",
            "blocks": [
                {"type": "paragraph", "text": "跨设备应用需要独立验证，不能将少量试件结果视为现场检测率。"}
            ],
        },
    }
