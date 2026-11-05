"""Record source, migration and dependency identities without reading credentials."""

import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
LOCKS = ("backend/uv.lock", "admin/package-lock.json", "miniprogram/package-lock.json")


def migration_heads(directory):
    revisions, parents = set(), set()
    for path in directory.glob("*.py"):
        for node in ast.parse(path.read_text()).body:
            if not isinstance(node, ast.Assign):
                continue
            names = [n.id for n in node.targets if isinstance(n, ast.Name)]
            if not set(names) & {"revision", "down_revision"}:
                continue
            value = ast.literal_eval(node.value)
            if "revision" in names:
                revisions.add(value)
            if "down_revision" in names and value:
                parents.update(value if isinstance(value, (list, tuple)) else [value])
    missing = parents - revisions
    if missing:
        raise ValueError("Migration parents missing: " + ", ".join(sorted(missing)))
    heads = sorted(revisions - parents)
    if len(heads) != 1:
        raise ValueError("A release must have exactly one migration head")
    return heads


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phone-version", required=True)
    parser.add_argument("--allow-dirty", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.phone_version):
        parser.error("Phone version must use major.minor.patch")
    status = subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=ROOT, text=True
    )
    if status.strip() and not args.allow_dirty:
        parser.error("Commit changes before creating a release manifest")
    result = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "working_tree_clean": not bool(status.strip()),
        "migration_heads": migration_heads(ROOT / "backend/migrations/versions"),
        "phone_version": args.phone_version,
        "lock_sha256": {
            p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in LOCKS
        },
        "scope": "Source identity; not proof of deployment, phone upload, or physical-phone acceptance",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
