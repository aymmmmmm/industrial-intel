"""供稿恢复：临时读取失败、写稿失败后的新版本，以及模型账户不可用。"""

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app import auxiliary_review, collection, collection_worker, extraction, model_account, paper_source, worker
from app.codex_provider import GenerationFailure
from app.config import settings
from app.extraction import ImportFailure, TransientImportFailure
from app.models import (
    Article,
    CollectionBudget,
    CollectionItem,
    DocumentVersion,
    EditorialReviewTask,
    Event,
    GenerationTask,
    ImportTask,
    now,
)
from test_collection import discover, import_items, pipeline  # noqa: F401


def fail_download(monkeypatch, failure):
    calls = []

    def download(url):
        calls.append(url)
        raise failure

    monkeypatch.setattr(worker, "download", download)
    return calls


def move_clock(monkeypatch, at):
    for module in (worker, collection, collection_worker, auxiliary_review):
        monkeypatch.setattr(module, "now", lambda: at)


def only_import(sessions):
    with sessions() as db:
        return db.scalar(select(ImportTask))


def test_transient_import_failure_retries_with_delay_then_allows_manual_retry(pipeline, monkeypatch):  # noqa: F811
    client, sessions, _, _ = pipeline
    item_id = discover(pipeline, monkeypatch)[0]
    calls = fail_download(monkeypatch, TransientImportFailure("公共 DNS 查询失败"))
    task_id, start = only_import(sessions).id, now()
    # 每组依次为：经过的时间、累计下载次数、任务状态。
    for elapsed, downloads, status in (
        (timedelta(0), 1, "queued"),
        (timedelta(minutes=9), 1, "queued"),
        (timedelta(minutes=11), 2, "queued"),
        (timedelta(minutes=60), 2, "queued"),
        (timedelta(minutes=72), 3, "failed"),
        (timedelta(days=1), 3, "failed"),
    ):
        move_clock(monkeypatch, start + elapsed)
        worker.import_document.run(task_id)
        collection_worker.reconcile()
        assert (len(calls), only_import(sessions).status) == (downloads, status)
    with sessions() as db:
        assert db.get(CollectionItem, item_id).status == "failed"
    assert client.post(f"/api/admin/collection/items/{item_id}/retry").status_code == 200
    import_items(pipeline, monkeypatch)
    assert only_import(sessions).status == "succeeded"


def test_permanent_failure_and_manual_import_are_not_retried(pipeline, monkeypatch):  # noqa: F811
    client, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch)
    fail_download(monkeypatch, ImportFailure("来源返回 HTTP 404"))
    worker.import_document.run(only_import(sessions).id)
    assert only_import(sessions).status == "failed"
    task = client.post(
        "/api/admin/imports", json={"url": "https://source.example/manual", "request_key": "manual-import"}
    ).json()
    fail_download(monkeypatch, TransientImportFailure("公共 DNS 查询失败"))
    worker.import_document.run(task["id"])
    with sessions() as db:
        assert db.get(ImportTask, task["id"]).status == "failed"


@pytest.mark.parametrize("status,transient", [(3, False), (2, True)])
def test_dns_answer_distinguishes_missing_host_from_temporary_failure(monkeypatch, status, transient):
    class Response:
        status = 200

        def read(self, _):
            return json.dumps({"Status": answer}).encode()

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, *_args, **_kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass

    answer = status
    monkeypatch.setattr(extraction.http.client, "HTTPSConnection", Connection)
    with pytest.raises(ImportFailure) as failure:
        extraction.doh_addresses("source.example")
    assert isinstance(failure.value, TransientImportFailure) is transient


@pytest.mark.parametrize("pdf_failure", [ImportFailure, TransientImportFailure])
def test_paper_failure_is_transient_when_any_full_text_read_is(pdf_failure):
    page = b"<html><head><title>T</title></head><body><p>" + b"Abstract text. " * 10 + b"</p></body></html>"

    def fetch(url):
        raise (pdf_failure if "/pdf/" in url else ImportFailure)("读取失败")

    url = "https://arxiv.org/abs/2611.12345v1"
    with pytest.raises(ImportFailure) as failure:
        paper_source.resolve_paper(url, (page, "text/html", url), fetch)
    assert type(failure.value) is pdf_failure


def test_new_paper_version_is_selected_after_the_first_draft_failed(pipeline, monkeypatch):  # noqa: F811
    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch, ("a", "b"))
    import_items(pipeline, monkeypatch, unique=True)
    with sessions() as db:
        first, second = db.scalars(select(CollectionItem).order_by(CollectionItem.title)).all()
        for number, item in enumerate((first, second), start=1):
            version = db.get(DocumentVersion, db.get(ImportTask, item.import_id).version_id)
            version.final_url = f"https://arxiv.org/abs/2611.12345v{number}"
            version.parser_version = "arxiv-fulltext-v1"
        db.get(ImportTask, second.import_id).status = "processing"
        first_id, second_id, second_import = first.id, second.id, second.import_id
        db.commit()
    collection_worker.reconcile()
    with sessions() as db:
        task = db.get(GenerationTask, db.get(CollectionItem, first_id).generation_id)
        task.status, task.error_code, task.finished_at = "failed", "invalid_quote", now()
        db.get(ImportTask, second_import).status = "succeeded"
        db.commit()
    collection_worker.reconcile()
    with sessions() as db:
        assert db.get(CollectionItem, first_id).status == "failed"
        assert db.get(CollectionItem, second_id).status == "generating"
        assert db.scalar(select(CollectionBudget.reserved)) == 2


@pytest.fixture
def unpaid(pipeline, monkeypatch):  # noqa: F811
    """两篇稿件已排队、一篇仍待导入；第一篇写稿时账户余额不足。"""
    _, sessions, _, _ = pipeline
    discover(pipeline, monkeypatch, ("a", "b", "c"))
    import_items(pipeline, monkeypatch, unique=True)
    with sessions() as db:
        late = db.scalars(select(CollectionItem).order_by(CollectionItem.title)).all()[-1]
        db.get(ImportTask, late.import_id).status = "processing"
        late_id, late_import = late.id, late.import_id
        db.commit()
    collection_worker.reconcile()
    calls = []

    def provider(task, _run_dir):
        calls.append(task.id)
        raise GenerationFailure("insufficient_balance", "账户余额不足")

    monkeypatch.setattr(worker, "run_generation", provider)
    with sessions() as db:
        tasks = list(db.scalars(select(GenerationTask.id).order_by(GenerationTask.created_at)))
        db.get(ImportTask, late_import).status = "succeeded"
        db.commit()
    assert len(tasks) == 2
    for task_id in tasks:
        worker.generate_article.run(task_id)
    return pipeline, tasks, late_id, calls


def reserved(sessions):
    with sessions() as db:
        return db.scalar(select(func.sum(CollectionBudget.reserved)))


def test_unusable_account_keeps_tasks_and_quota_then_recovers(unpaid, monkeypatch):
    (_, sessions, _, _), tasks, late_id, calls = unpaid
    collection_worker.reconcile()
    with sessions() as db:
        assert [db.get(GenerationTask, t).status for t in tasks] == ["failed", "queued"]
        late = db.get(CollectionItem, late_id)
        assert late.status == "ready" and "已暂停自动生成" in late.reason
        failed_at = db.get(GenerationTask, tasks[0]).finished_at
    assert calls == tasks[:1] and reserved(sessions) == 2

    # 暂停期过后只用已排队的任务确认账户，不预约新名额。
    move_clock(monkeypatch, failed_at + model_account.HOLD + timedelta(minutes=1))
    collection_worker.reconcile()
    assert reserved(sessions) == 2
    worker.generate_article.run(tasks[1])
    assert calls == tasks

    # 账户恢复后，等待的条目正常进入写稿。
    with sessions() as db:
        task = db.get(GenerationTask, tasks[1])
        task.status, task.error_code, task.finished_at = "succeeded", None, task.finished_at + timedelta(minutes=1)
        db.commit()
    collection_worker.reconcile()
    with sessions() as db:
        assert db.get(CollectionItem, late_id).status == "generating"


def test_manual_retry_and_provider_change_ignore_the_pause(unpaid, monkeypatch):
    (client, sessions, _, _), tasks, _, calls = unpaid
    assert client.post(f"/api/admin/generations/{tasks[1]}/retry").status_code == 200
    worker.generate_article.run(tasks[1])
    assert calls == tasks
    with sessions() as db:
        assert model_account.in_hold(db, now())
        monkeypatch.setattr(settings, "generation_provider", "deepseek")
        assert not model_account.in_hold(db, now())


def test_response_with_usage_proves_the_account_works(unpaid):
    (_, sessions, _, _), tasks, _, _ = unpaid
    with sessions() as db:
        task = db.get(GenerationTask, tasks[1])
        task.status, task.error_code, task.usage, task.finished_at = "failed", "invalid_quote", {"tokens": 1}, now()
        db.commit()
        assert not model_account.in_hold(db, now())


def test_queued_review_waits_while_account_is_unusable(unpaid, monkeypatch):
    (_, sessions, ids, _), _, _, _ = unpaid
    with sessions() as db:
        event = Event(event_key="queued-review", title="T", category="phm")
        db.add(event)
        db.flush()
        article = Article(event_id=event.id, title="T", category="phm")
        db.add(article)
        db.flush()
        review = EditorialReviewTask(
            article_id=article.id, version=1, requested_by=ids["admin"], provider="codex", model="m",
            reasoning_effort="low", source_snapshot={}, prompt="", output_schema={},
        )
        db.add(review)
        db.commit()
        review_id = review.id
    auxiliary_review.run_review.run(review_id)
    with sessions() as db:
        assert db.get(EditorialReviewTask, review_id).status == "queued"
