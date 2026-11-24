"""Read-only comparison at a captured instant or the first recorded generation of a Beijing day."""

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import sys

from sqlalchemy import select, text

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import collection, collection_selection as selection, generation
from app.codex_provider import GenerationFailure
from app.db import SessionLocal
from app.models import CollectionItem, DocumentVersion, GenerationTask, ImportTask, now


def legacy_order(rows):
    groups = defaultdict(list)
    for row in sorted(rows, key=lambda c: (-c.published.toordinal(), c.created, c.id)):
        groups[row.publisher].append(row)
    positions = [(n, c) for items in groups.values() for n, c in enumerate(items)]
    positions.sort(
        key=lambda pair: (
            pair[0],
            -pair[1].published.toordinal(),
            pair[1].created,
            pair[1].id,
        )
    )
    return [c for _, c in positions]


def describe(rows):
    return {
        "topics": dict(Counter(c.category for c in rows)),
        "publishers": dict(Counter(c.publisher for c in rows)),
        "items": [
            {
                "id": c.id,
                "title": c.title,
                "publisher": c.publisher,
                "topic": c.category,
                "original_date": c.published.isoformat(),
                "event": c.event,
                "relevance": c.relevance,
            }
            for c in rows
        ],
    }


def replay(db, day=None, *, at=None):
    """With day, reconstruct before its first reservation. At a live observation use at alone."""
    if day is not None and at is not None:
        raise ValueError("请选择按日重建或按当前观测时刻记录")
    at = at or now()
    start = datetime.combine(day or at.astimezone(selection.BEIJING).date(), time.min, selection.BEIJING)
    end = start + timedelta(days=1)
    actual = db.execute(
        select(GenerationTask.created_at, GenerationTask.request_key, CollectionItem.config)
        .join(
            CollectionItem,
            GenerationTask.request_key == "collection-generate:" + CollectionItem.id,
        )
        .where(GenerationTask.created_at >= start, GenerationTask.created_at < end)
        .order_by(GenerationTask.created_at, GenerationTask.id)
    ).all()
    if day:
        at = actual[0].created_at if actual else min(at, end - timedelta(microseconds=1))
    history = selection.selection_history(db, at)
    rows = selection.available(db, at, historical=day is not None)
    eligible, excluded = [], Counter()
    fingerprints = {}
    for row in rows:
        item = db.get(CollectionItem, row.id)
        version = db.get(DocumentVersion, db.get(ImportTask, item.import_id).version_id)
        data = generation.GenerationInput(
            document_version_id=version.id,
            request_key="replay-" + row.id,
            publisher=row.publisher,
            category=row.category,
            nature=item.config["nature"],
        )
        try:
            generation.source_snapshot(version, data)
        except GenerationFailure as exc:
            excluded[exc.code] += 1
            continue
        fingerprints[row.id] = (version.content_hash, collection.body_fingerprint(version))
        if any(k in history.event_owners for k in row.event_keys):
            excluded["event_already_generated"] += 1
        else:
            eligible.append(row)
    budget = collection.daily_limit(db)
    # Both alternatives start with the same fresh allowance in the same observed pool.
    history.by_category.clear()
    history.by_publisher.clear()
    previous, proposed = [], []
    # The previous worker already reused exact hashes and identical full text before spending a slot.
    used = set()
    for c in legacy_order(eligible):
        if used.isdisjoint(fingerprints[c.id]):
            previous.append(c)
            used.update(fingerprints[c.id])
        if len(previous) == budget:
            break
    queue = list(eligible)
    while queue and len(proposed) < budget:
        pick = next(selection.ranked_candidates(queue, at, history, limit=1), None)
        if not pick:
            break
        proposed.append(pick)
        history.by_category[pick.category] += 1
        history.by_publisher[pick.publisher] += 1
        history.event_owners.update(dict.fromkeys(pick.event_keys, pick.id))
        used = set(fingerprints[pick.id])
        queue = [c for c in queue if used.isdisjoint(fingerprints[c.id])]
    return {
        "at": at.astimezone(selection.BEIJING).isoformat(),
        "comparison_allowance": budget,
        "comparison": "同一时点可取得并通过全文检查的原文，各以新六个名额对照；不调用模型。实际名额以生产配额表为准。",
        "historical_limits": (
            "按首个采集生成任务之前已完成的导入重建。来源和管理员开关沿用当前状态；旧的排队状态变化及当时正文修订无法完整重建。"
            if day
            else None
        ),
        "metadata_candidates": len(rows),
        "eligible": len(eligible),
        "excluded": dict(excluded),
        "distinct_events": len({c.event for c in eligible}),
        "actual_collection_tasks": len(actual),
        "actual_by_publisher": dict(Counter(row.config["publisher"] for row in actual)),
        "old": describe(previous),
        "new": describe(proposed),
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--day",
        type=date.fromisoformat,
        action="append",
        help="可重复，按北京时间日期回放",
    )
    args = cli.parse_args()
    with SessionLocal() as session:
        if session.get_bind().dialect.name == "postgresql":
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        elif session.get_bind().dialect.name == "sqlite":
            session.execute(text("PRAGMA query_only=ON"))
        print(
            json.dumps(
                [replay(session, d) for d in (args.day or [None])],
                ensure_ascii=False,
                indent=2,
            )
        )
