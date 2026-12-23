"""Serve an atomically replaced, time-limited public reader edition on cloud loopback."""

import argparse
import base64
import fcntl
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.util import module_from_spec, spec_from_file_location
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, unquote, urlsplit
from urllib.request import Request, urlopen

SOURCE = "http://127.0.0.1:18769/internal/reader-snapshot"
ROOT = Path("/var/lib/industrial-intel-reader")
MAX_AGE = 15 * 60
MAX_RAW = 48 * 1024 * 1024
MAX_WIRE = 32 * 1024 * 1024
TOKEN = r"[A-Za-z0-9_-]{1,64}"
ORIGIN = (418, {"detail": "请查询源服务"})


def load_search_rules():
    script = Path(__file__).resolve()
    rules = script.with_name("reader_search.py")
    if not rules.is_file():
        rules = script.parents[2] / "backend" / "app" / "reader_search.py"
    spec = spec_from_file_location("reader_search", rules)
    search = module_from_spec(spec)
    spec.loader.exec_module(search)
    return search


search = load_search_rules()


def unpack(raw):
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        decoded = stream.read(MAX_RAW + 1)
    if len(decoded) > MAX_RAW:
        raise ValueError("公开副本解压后超过容量")
    snap = json.loads(decoded)
    if snap.get("format") != 1 or set(snap) != {
        "format",
        "articles",
        "archive_search",
        "digests",
        "digest_cards",
        "topics",
        "aliases",
        "overview",
        "assets",
    }:
        raise ValueError("未知公开副本格式")
    if len(snap["articles"]) != snap["overview"]["total"]:
        raise ValueError("公开目录不完整")
    return snap


def atomic(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        try:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
            file.close()
            os.replace(file.name, path)
        finally:
            Path(file.name).unlink(missing_ok=True)


def meta(directory):
    try:
        pointer = json.loads((directory / "current.json").read_bytes())
        if re.fullmatch(r"[0-9a-f]{64}", pointer["sha"]):
            return pointer
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {}


def refresh(directory, source=SOURCE):
    directory.mkdir(exist_ok=True, parents=True)
    with (directory / "refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = meta(directory)
        sha = previous.get("sha")
        headers = {}
        previous_file = directory / (sha + ".gz") if sha else None
        if previous_file and previous_file.is_file() and previous_file.stat().st_size <= MAX_WIRE:
            if hashlib.sha256(previous_file.read_bytes()).hexdigest() == sha:
                headers["If-None-Match"] = '"' + sha + '"'
        try:
            response = urlopen(Request(source, headers=headers), timeout=50)
        except HTTPError as error:
            if error.code != 304 or not headers:
                raise
            response = error
        with response:
            checked = int(response.headers["X-Intel-Snapshot-At"])
            if not 0 <= time.time() - checked < MAX_AGE or checked < previous.get("checked_at", 0):
                raise ValueError("源服务核对时间无效")
            tag = response.headers["ETag"]
            if response.getcode() == 304:
                if tag != '"' + sha + '"':
                    raise ValueError("源服务版本不一致")
            else:
                raw = response.read(MAX_WIRE + 1)
                sha = hashlib.sha256(raw).hexdigest()
                if len(raw) > MAX_WIRE or tag != '"' + sha + '"':
                    raise ValueError("公开副本大小或校验值不符")
                unpack(raw)
                atomic(directory / (sha + ".gz"), raw)
        atomic(directory / "current.json", json.dumps({"sha": sha, "checked_at": checked}).encode())
        keep = {sha, previous.get("sha")}
        for path in directory.glob("*.gz"):
            if path.stem not in keep and re.fullmatch(r"[0-9a-f]{64}", path.stem):
                path.unlink()
        return sha, checked


def read_page(items, query):
    offset, limit = int(query.get("offset", 0)), int(query.get("limit", 20))
    if not 1 <= limit <= 100 or offset < 0:
        return ORIGIN
    return 200, {"items": items[offset : offset + limit], "total": len(items)}


def public_result(snap, target):
    uri = urlsplit(target)
    if uri.scheme or uri.netloc or uri.fragment or len(target) > 8192:
        return ORIGIN
    path = unquote(uri.path)
    pairs = parse_qsl(uri.query, keep_blank_values=True, max_num_fields=12)
    query = dict(pairs)
    if len(query) != len(pairs) or len(query.get("q", "")) > 200:
        return ORIGIN
    if path == "/api/reader/overview" and not query:
        return 200, snap["overview"]
    if path == "/api/reader/articles" and query.keys() <= {
        "category",
        "direction",
        "topic_id",
        "limit",
        "offset",
        "q",
    }:
        term = query.get("q", "").strip().casefold()
        if term and snap["archive_search"]:
            return ORIGIN
        direction = query.get("direction")
        if direction and direction not in search.DIRECTIONS:
            return ORIGIN
        rows = []
        aliases = search.alias_topic_ids(term, snap["aliases"])
        for row in snap["articles"]:
            card = row["card"]
            topics = row["topics"]
            ids = {t["id"] for t in topics}
            if query.get("category") and query["category"] != card["content"]["category"]:
                continue
            if direction and card["content"]["category"] not in search.DIRECTIONS[direction]:
                continue
            if query.get("topic_id") and query["topic_id"] not in ids:
                continue
            if term and not search.article_matches(term, row["detail"]["content"], topics, aliases):
                continue
            rows.append(card)
        return read_page(rows, query)
    if path == "/api/reader/topics" and query.keys() <= {"facet", "q"}:
        facet, term = query.get("facet"), query.get("q", "").casefold()
        if facet and facet not in {"org", "field", "tech", "product"}:
            return ORIGIN
        rows = [
            t for t in snap["topics"] if (not facet or t["facet"] == facet) and term in t["name"].casefold()
        ]
        return 200, {"items": rows, "total": len(rows)}
    if path == "/api/digests" and query.keys() <= {"limit", "offset", "kind", "compact"}:
        if query.get("compact", "").lower() not in {"true", "1"}:
            return ORIGIN
        if "kind" in query and query["kind"] not in {"daily", "weekly"}:
            return ORIGIN
        cards = [c for c in snap["digest_cards"] if "kind" not in query or c["kind"] == query["kind"]]
        return read_page(cards, query)
    if query:
        return ORIGIN
    if match := re.fullmatch(r"/api/reader/articles/(" + TOKEN + ")", path):
        for row in snap["articles"]:
            if row["card"]["id"] == match[1]:
                return (200, row["detail"]) if "detail" in row else ORIGIN
        return ORIGIN
    if match := re.fullmatch(r"/api/digests/(" + TOKEN + ")", path):
        for row in snap["digests"]:
            if row["id"] == match[1]:
                return 200, row
        return ORIGIN
    if match := re.fullmatch(r"/api/reader/topics/((?:org|product|field|tech):" + TOKEN + ")", path):
        return next(((200, t) for t in snap["topics"] if t["id"] == match[1]), ORIGIN)
    if path in snap["assets"]:
        return 200, tuple(snap["assets"][path])
    return ORIGIN


class ReaderServer(HTTPServer):
    def __init__(self, port, directory):
        super().__init__(("127.0.0.1", port), Handler)
        self.directory = directory
        self.version = None
        self.snapshot = None

    def current(self):
        pointer = meta(self.directory)
        checked = pointer.get("checked_at", 0)
        if not 0 <= time.time() - checked < MAX_AGE:
            return None, None
        sha = pointer["sha"]
        if self.version != sha:
            raw = (self.directory / (sha + ".gz")).read_bytes()
            if len(raw) > MAX_WIRE or hashlib.sha256(raw).hexdigest() != sha:
                raise ValueError("副本文件不完整")
            self.snapshot = unpack(raw)
            self.version = sha
        return self.snapshot, checked


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        checked = None
        if any(key in self.headers for key in ("Cookie", "Authorization", "X-CSRF-Token")):
            status, data = ORIGIN
        else:
            try:
                snap, checked = self.server.current()
            except (OSError, TypeError, KeyError, ValueError):
                snap = None
            if snap is None:
                status, data = 503, {"detail": "公开副本已过期或暂不可用"}
            else:
                try:
                    status, data = public_result(snap, self.path)
                except (ValueError, TypeError):
                    status, data = ORIGIN
        if isinstance(data, tuple):
            media, encoded = data
            body = base64.b64decode(encoded)
        else:
            media = "application/json"
            body = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if checked and status in {200, 404}:
            self.send_header("X-Intel-Snapshot-At", str(checked))
            self.send_header("X-Intel-Serving", "cloud-replica")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["refresh", "serve"])
    parser.add_argument("--directory", type=Path, default=ROOT)
    parser.add_argument("--port", type=int, default=18772)
    args = parser.parse_args()
    if args.command == "refresh":
        sha, checked = refresh(args.directory)
        print(f"public reader revision={sha[:12]} checked_at={checked}")
    else:
        with ReaderServer(args.port, args.directory) as server:
            server.serve_forever()


if __name__ == "__main__":
    main()
