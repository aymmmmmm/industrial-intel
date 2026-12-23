"""Collect runtime state independently of Celery and publish an atomic private snapshot."""

from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import urllib.error
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def public_health():
    """Check the configured public endpoint without logging platform diagnostics."""

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    try:
        config = json.loads((ROOT / "miniprogram/phone.config.json").read_text())
        base = config.get("apiBase", config.get("api_base", ""))
        if not base.startswith("https://"):
            return {"status": "unknown", "detail": "手机 HTTPS 地址未配置"}
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect()
        )
        try:
            with opener.open(base.rstrip("/") + "/health", timeout=6) as response:
                body = json.loads(response.read(1024))
                if response.status == 200 and body.get("status") == "ok":
                    return {
                        "status": "ok",
                        "detail": "128 经公网域名访问健康接口成功；不代表手机验收",
                    }
        except Exception:
            pass
        try:
            with opener.open(
                base.replace("https://", "http://", 1).rstrip("/") + "/health",
                timeout=6,
            ):
                pass
        except urllib.error.HTTPError as error:
            if error.code == 302 and error.headers.get("Location", "").startswith(
                "https://dnspod.qcloud.com/static/webblock.html"
            ):
                return {
                    "status": "critical",
                    "detail": "腾讯云返回域名备案阻断页面，公网 HTTPS 尚不可用",
                }
        except Exception:
            pass
        return {
            "status": "critical",
            "detail": "128 到公网健康接口失败，需检查公网连接；云端内部状态另列",
        }
    except Exception:
        return {"status": "unknown", "detail": "公网入口配置或检查结果不可读取"}


def figure_check(data_dir, now):
    try:
        tick = json.loads((data_dir / "operations" / "figure-tick.json").read_text())
        elapsed = now - datetime.fromisoformat(tick["checked_at"])
        if elapsed > timedelta(minutes=15):
            return "critical", f"配图任务已 {int(elapsed.total_seconds() // 60)} 分钟没有完成检查"
        retries = len(tick["retries"])
        issues = len(tick["manual_issues"])
        unavailable = len(tick.get("unavailable_previews", []))
        candidates = len(tick["review_candidates"])
        errors = tick["processed"].get("error", 0)
        return ("warning" if retries or issues or errors or candidates or unavailable else "ok",
                f"已发布文章关联原文 {tick['documents']} 份，题图待核对 {candidates} 张，"
                f"原文待重试 {retries} 份，原站预览异常 {unavailable} 项，官方补充图异常 {issues} 张，本轮处理错误 {errors} 项")
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown", "尚无可读取的配图定时检查结果"


def main():
    from redis import Redis
    from sqlalchemy import create_engine, func, select, text
    from sqlalchemy.orm import Session
    from app.config import settings
    from app.models import (
        CollectionPlan,
        CollectionRun,
        DigestTask,
        DigestSchedule,
        CollectionBudget,
        GenerationTask,
        EditorialReviewTask,
        ImportTask,
    )

    os.umask(0o077)
    now = datetime.now(timezone.utc)
    checks, sources, tasks = [], [], []
    observed = None

    def add(key, label, status, detail):
        checks.append({"key": key, "label": label, "status": status, "detail": detail})

    def disk(key, label, percent):
        add(
            key,
            label,
            "critical" if percent >= 90 else "warning" if percent >= 80 else "ok",
            f"已使用 {percent}%",
        )

    def backup_age(key, label, created, detail):
        age = (now - datetime.fromisoformat(created)).total_seconds() / 3600
        add(
            key,
            label,
            "critical"
            if age > 48
            else "warning"
            if age > 26
            else "unknown"
            if age < -1
            else "ok",
            detail + f"；距备份创建 {max(0, age):.1f} 小时",
        )

    for name, label in [
        ("api", "内容接口"),
        ("imports", "原文处理"),
        ("generation", "模型生成"),
        ("scheduler", "定时调度"),
        ("tunnel", "云端连接"),
    ]:
        try:
            run = subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "is-active",
                    "industrial-intel-" + name + ".service",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            status = run.stdout.strip()
            add(
                name,
                label,
                "ok" if status == "active" else "critical",
                status or "状态不可读取",
            )
        except Exception:
            add(name, label, "unknown", "未能读取服务状态")
    add("article_figures", "文章配图", *figure_check(settings.data_dir, now))
    engine = create_engine(
        settings.database_url,
        connect_args={"connect_timeout": 5},
        execution_options={"timeout": 5},
    )
    try:
        with Session(engine) as db:
            db.execute(text("SET statement_timeout = 5000"))
            db.execute(select(1))
            add("database", "数据库", "ok", "连接及查询成功")
            from app.runtime_observation import observation

            observed = observation(db)
            notice = observed["notifications"]
            readiness = observed["notification_readiness"]
            daily = readiness["kinds"]["daily"]
            add(
                "notification_delivery",
                "微信通知",
                "warning" if not daily["ready"] or any(notice.get(k) for k in ("unknown", "failed", "blocked")) else "ok",
                f"{readiness['configuration']}。日报偏好 {daily['subscribers']} 人，已绑定 {daily['bound']} 人，"
                f"可发送 {daily['ready']} 人。近七日微信已受理 {notice.get('sent', 0)} 条，"
                f"待配置或授权 {notice.get('blocked', 0)} 条，结果未知 {notice.get('unknown', 0)} 条，失败 {notice.get('failed', 0)} 条",
            )
            add(
                "source_discovery",
                "新来源发现",
                "warning" if observed["discovery"].get("failed") else "ok",
                f"最近检查成功 {observed['discovery'].get('succeeded', 0)} 组，失败 {observed['discovery'].get('failed', 0)} 组",
            )
            for model, name, minutes in [
                (ImportTask, "原文导入", 5),
                (CollectionRun, "固定采集", 5),
                (GenerationTask, "文章生成", 32),
                (EditorialReviewTask, "原文辅助审核", 32),
                (DigestTask, "汇总生成", 32),
            ]:
                counts = dict(
                    db.execute(
                        select(model.status, func.count()).group_by(model.status)
                    ).all()
                )
                failed = db.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(
                        model.status == "failed",
                        model.finished_at >= now - timedelta(hours=24),
                    )
                )
                stuck = db.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(
                        model.status == "processing",
                        model.started_at < now - timedelta(minutes=minutes),
                    )
                )
                tasks.append(
                    {
                        "name": name,
                        "queued": counts.get("queued", 0),
                        "processing": counts.get("processing", 0),
                        "recent_failures": failed,
                    }
                )
                add(
                    model.__tablename__,
                    name,
                    "warning" if stuck or failed else "ok",
                    f"近 24 小时失败 {failed} 项；处理超过 {minutes} 分钟 {stuck} 项",
                )
            schedule = db.get(DigestSchedule, "team")
            if schedule:
                add(
                    "digest_schedule",
                    "日报与周报调度",
                    "warning" if not schedule.enabled or schedule.last_error else "ok",
                    f"{'已启用' if schedule.enabled else '未启用'}；下次日报 {schedule.next_daily.astimezone(ZoneInfo('Asia/Shanghai')):%m-%d %H:%M}；下次周报 {schedule.next_weekly.astimezone(ZoneInfo('Asia/Shanghai')):%m-%d %H:%M}（北京时间）"
                    + (f"；{schedule.last_error}" if schedule.last_error else ""),
                )
            from app.operations_checks import content_checks

            checks.extend(content_checks(db, now))
            day = (now + timedelta(hours=8)).date()
            budget = db.get(CollectionBudget, day)
            add(
                "generation_budget",
                "每日自动生成限额",
                "ok",
                f"北京时间 {day} 已预约 {budget.reserved if budget else 0}/{settings.collection_daily_generation_limit} 篇",
            )
            for plan in db.scalars(
                select(CollectionPlan).where(CollectionPlan.enabled.is_(True))
            ):
                sources.append(
                    {
                        "name": plan.name,
                        "failures": plan.consecutive_failures,
                        "last_success_at": plan.last_success_at.isoformat()
                        if plan.last_success_at
                        else None,
                        "next_check_at": plan.next_check_at.isoformat(),
                    }
                )
            failures = sum(s["failures"] > 0 for s in sources)
            add(
                "sources",
                "信息源采集",
                "warning" if failures else "ok",
                f"启用 {len(sources)} 个来源，其中 {failures} 个连续失败",
            )
    except Exception:
        add(
            "database_read",
            "数据库监测",
            "critical",
            "连接或查询失败，任务及来源状态未知",
        )
    finally:
        engine.dispose()
    try:
        client = Redis.from_url(
            settings.redis_url, socket_connect_timeout=5, socket_timeout=5
        )
        client.ping()
        client.close()
        add("redis", "任务队列连接", "ok", "Redis 响应正常")
    except Exception:
        add("redis", "任务队列连接", "critical", "Redis 无法连接")
    usage = shutil.disk_usage(ROOT)
    disk(
        "local_disk", "128 磁盘", round(usage.used / (usage.used + usage.free) * 100, 1)
    )
    try:
        manifests = [
            p
            for p in (ROOT / "data/backups").glob("*/manifest.json")
            if not p.parent.name.endswith(".partial")
            and not p.parent.name.startswith("recovery-")
        ]
        latest = max(manifests)
        manifest = json.loads(latest.read_text())
        backup_age("backup", "本地备份", manifest["created_at"], latest.parent.name)
    except Exception:
        add("backup", "本地备份", "critical", "未找到可读取的完整备份")
    try:
        offsite = json.loads((ROOT / "data/operations/offsite-backup.json").read_text())
        if not offsite["success"]:
            add(
                "offsite",
                "异地备份",
                "critical",
                "最近一次传输未完成：" + offsite.get("error", "未知"),
            )
        else:
            backup_age(
                "offsite",
                "异地备份",
                offsite["backup_created_at"],
                offsite["ciphertext"],
            )
    except Exception:
        offsite = None
        add("offsite", "异地备份", "unknown", "尚无传输结果")
    spec = importlib.util.spec_from_file_location(
        "offsite", ROOT / "scripts/offsite-backup.py"
    )
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    add("recovery_key", "恢复密钥", *helper.recovery_key_status())
    try:
        remote_path = (
            offsite["remote_path"] if offsite and offsite.get("success") else ""
        )
        remote = json.loads(
            helper.remote_python(f"""import json, shutil, urllib.request, pathlib, hashlib
u=shutil.disk_usage('/home/ubuntu')
try:
    with urllib.request.urlopen('http://127.0.0.1:18770/api/health', timeout=8) as r: healthy=r.status==200
except Exception: healthy=False
p=pathlib.Path({remote_path!r})
print(json.dumps({{'healthy':healthy,'disk':round(u.used/(u.used+u.free)*100,1),'sha256':hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None}}))
""")
        )
        disk("cloud_disk", "云服务器磁盘", remote["disk"])
        add(
            "gateway",
            "云端内部阅读接口",
            "ok" if remote["healthy"] else "critical",
            "云端内部转发成功；公网访问单独检查"
            if remote["healthy"]
            else "网关无法访问后端",
        )
        if offsite and offsite.get("success"):
            matched = remote["sha256"] == offsite["sha256"]
            add(
                "remote_backup",
                "云端备份文件",
                "ok" if matched else "critical",
                "密文存在且 SHA256 一致" if matched else "文件缺失或 SHA256 不一致",
            )
    except Exception:
        add("cloud", "云端监测", "unknown", "SSH 或远程状态读取失败，云端当前状态未知")
    public = public_health()
    add("public_https", "公网 HTTPS", public["status"], public["detail"])
    from alerts import notify

    checks.append(
        notify(
            checks,
            now,
            ROOT / "data/credentials/alert-webhook",
            ROOT / "data/operations/alert-state.json",
        )
    )
    priorities = {"ok": 0, "warning": 1, "unknown": 2, "critical": 3}
    report = {
        "checked_at": now.isoformat(),
        "status": max((c["status"] for c in checks), key=priorities.get),
        "checks": checks,
        "sources": sources,
        "tasks": tasks,
        "observation": observed,
    }
    path = ROOT / "data/operations/latest.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    pending.replace(path)
    # Keep one private snapshot per UTC hour for a complete weekly observation.
    history = path.parent / "history"
    history.mkdir(mode=0o700, exist_ok=True)
    hour = history / (now.strftime("%Y%m%dT%H") + ".json")
    temporary = hour.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(hour)
    cutoff = now - timedelta(days=8)
    for saved in history.glob("????????T??.json"):
        try:
            at = datetime.strptime(saved.stem, "%Y%m%dT%H").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if at < cutoff:
            saved.unlink()
    # Reuse this monitor cycle for release observation; do not start a second scheduler.
    from runtime_audit import write_report

    write_report(report)
    print(
        json.dumps(
            {
                "checked_at": report["checked_at"],
                "status": report["status"],
                "checks": len(checks),
            }
        )
    )


if __name__ == "__main__":
    main()
