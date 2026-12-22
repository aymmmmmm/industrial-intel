import argparse
import getpass

from sqlalchemy import select

from .auth import hash_password
from .db import SessionLocal
from .models import Member


def main():
    parser = argparse.ArgumentParser(description="工业情报本地管理命令")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-member")
    create.add_argument("username")
    create.add_argument("--name", required=True)
    create.add_argument("--role", choices=["admin", "member"], default="member")
    sub.add_parser("recover-imports")
    sub.add_parser("recover-generations")
    recover_daily = sub.add_parser("recover-daily-output", help="将旧自动日报的已保存输出恢复为待审核草稿")
    recover_daily.add_argument("issue_id")
    recover_daily.add_argument("--owner", required=True)
    seed = sub.add_parser("seed-collection")
    seed.add_argument("--owner", required=True)
    seed.add_argument("--enable", action="store_true")
    args = parser.parse_args()
    if args.command == "recover-imports":
        from .worker import recover_tasks

        print(f"重新提交 {recover_tasks()} 个等待任务")
        return
    if args.command == "recover-generations":
        from .worker import recover_generations

        print(f"重新提交 {recover_generations()} 个等待生成任务")
        return
    if args.command == "recover-daily-output":
        from .codex_provider import GenerationFailure
        from .digest_worker import recover_daily_output

        with SessionLocal() as db:
            member = db.scalar(select(Member).where(Member.username == args.owner))
            if not member or not member.active or member.role != "admin":
                parser.error("需要有效管理员账号")
            try:
                recovered = recover_daily_output(db, args.issue_id, member)
            except GenerationFailure as exc:
                parser.error(str(exc))
            db.commit()
        print("已恢复草稿，等待人工审核发布" if recovered else "本期已有汇总版本")
        return
    if args.command == "seed-collection":
        import json
        from .collection import PlanInput
        from .config import PROJECT_ROOT
        from .content import audit
        from .models import CollectionPlan

        configs = json.loads((PROJECT_ROOT / "configs/fixed-sources.json").read_text())
        with SessionLocal() as db:
            member = db.scalar(select(Member).where(Member.username == args.owner))
            if not member or not member.active or member.role != "admin":
                parser.error("需要有效管理员账号")
            added = 0
            for raw in configs:
                data = PlanInput.model_validate(raw)
                if db.scalar(select(CollectionPlan).where(CollectionPlan.name == data.name)):
                    continue
                plan = CollectionPlan(
                    name=data.name,
                    config=data.config.model_dump(),
                    enabled=args.enable and data.enabled,
                    requested_by=member.id,
                )
                db.add(plan)
                db.flush()
                audit(db, member, "collection.create", plan.id)
                added += 1
            db.commit()
        print(f"新增 {added} 个采集配置；已有配置保持不变")
        return
    password = getpass.getpass("新账号密码（至少 12 位）：")
    if len(password) < 12 or len(password) > 256:
        parser.error("密码长度须在 12 到 256 位之间")
    with SessionLocal() as db:
        if db.scalar(select(Member).where(Member.username == args.username)):
            parser.error("账号已存在")
        db.add(
            Member(
                username=args.username,
                display_name=args.name,
                role=args.role,
                password_hash=hash_password(password),
            )
        )
        db.commit()
    print("账号已创建")


if __name__ == "__main__":
    main()
