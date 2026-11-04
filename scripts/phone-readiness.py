"""Report phone release prerequisites without printing credentials or uploading code."""
import json
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def main():
    checks = {}
    config = ROOT / "miniprogram/phone.config.json"
    if config.exists():
        script = """const fs=require('node:fs');
const {validatePhoneConfig}=require('./miniprogram/scripts/phone-config.cjs');
try {validatePhoneConfig(JSON.parse(fs.readFileSync('miniprogram/phone.config.json','utf8')));}
catch(e){console.error(e.message);process.exit(1)}
"""
        result = subprocess.run(["node", "-e", script], cwd=ROOT, capture_output=True, text=True)
        checks["phone_config"] = {"ready": result.returncode == 0,
                                  "message": "已填写有效配置格式" if not result.returncode else result.stderr.strip()}
    else:
        checks["phone_config"] = {"ready": False, "message": "缺少手机配置"}
    key = ROOT / "data/credentials/wechat-upload.key"
    checks["upload_key"] = {"ready": key.is_file() and key.stat().st_mode & 0o077 == 0}
    for name in ("api", "imports", "generation", "scheduler", "tunnel"):
        result = subprocess.run(["systemctl", "--user", "is-active", f"industrial-intel-{name}.service"],
                                capture_output=True, text=True)
        checks[name] = {"ready": result.returncode == 0, "state": result.stdout.strip()}
    try:
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with client.open("http://127.0.0.1:8769/api/health", timeout=5) as response:
            checks["local_api"] = {"ready": json.load(response).get("status") == "ok"}
    except Exception:
        checks["local_api"] = {"ready": False}
    backups = ROOT / "data/backups"
    complete = sorted(p for p in backups.glob("*") if p.is_dir() and (p / "manifest.json").is_file()
                      and not p.name.endswith(".partial"))
    checks["backup"] = {"ready": bool(complete), "latest": complete[-1].name if complete else None}
    checks["public_https"] = {"ready": False, "message": "尚未配置有效的 HTTPS 地址"}
    if checks["phone_config"]["ready"]:
        from urllib.parse import urlsplit
        base = json.loads(config.read_text())["apiBase"].rstrip("/")
        try:
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with client.open(base + "/health", timeout=10) as response:
                assert urlsplit(response.url).netloc == urlsplit(base).netloc
                assert urlsplit(response.url).scheme == "https"
                assert json.load(response)["status"] == "ok"
            for endpoint, expected in (("/reader/articles", 401), ("/admin/overview", 404)):
                try:
                    with client.open(base + endpoint, timeout=10) as response:
                        code = response.status
                except urllib.error.HTTPError as error:
                    code = error.code
                assert code == expected
            checks["public_https"] = {"ready": True, "message": "证书校验、健康接口和访问隔离检查通过"}
        except Exception:
            checks["public_https"] = {"ready": False, "message": "HTTPS 证书、健康接口或访问隔离检查未通过"}
    print(json.dumps({"checks": checks, "performed_upload": False,
                      "manual_checks": ["微信后台合法域名", "体验成员与版本", "手机实测"],
                      "note": "本命令不推断平台上传或手机验收状态。"}, ensure_ascii=False, indent=2))
    return 0 if all(check["ready"] for check in checks.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
