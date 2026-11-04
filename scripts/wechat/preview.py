"""Read-only gallery of screenshots captured from the running developer tool."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2] / "artifacts/devtools-validation-20261103"
PAGES = [("today", "今日"), ("topics", "专题"), ("weekly", "周报"), ("me", "我的")]
ALLOWED = {key for key, _ in PAGES} | {"article", "report", "desktop"}
CARDS = "".join(f'<section data-page="{key}"><h2>{label}<a href="/{key}.png" target="_blank">查看原图</a></h2><iframe title="{label}" src="/{key}.html"></iframe></section>' for key, label in PAGES)
BUTTONS = '<button data-target="all" class="active">四页总览</button>' + "".join(f'<button data-target="{key}">{label}</button>' for key, label in PAGES)
INDEX = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>工业情报 · 开发者工具实际运行</title><style>
*{box-sizing:border-box}body{margin:0;background:#eceff3;color:#1d2129;font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}header{padding:24px 32px;background:white;border-bottom:1px solid #ddd}h1{font-size:23px;margin:0 0 6px}p{margin:0;color:#687487}nav{display:flex;gap:10px;flex-wrap:wrap;margin-top:18px}button{border:1px solid #dbe1ea;background:white;border-radius:8px;padding:8px 18px;font:inherit;cursor:pointer}.active{background:#1f5fd6;color:white;border-color:#1f5fd6}main{display:flex;justify-content:center;align-items:flex-start;flex-wrap:wrap;gap:28px;padding:24px}section{width:390px;max-width:100%}h2{font-size:18px;margin:0 0 10px;display:flex;align-items:center;justify-content:space-between}a{font-size:13px;color:#1f5fd6;text-decoration:none}iframe{border:1px solid #dbe1ea;width:390px;max-width:100%;height:740px;border-radius:16px;background:#f4f5f7;box-shadow:0 8px 30px #0000000a}[hidden]{display:none!important}@media(max-width:460px){header{padding:20px}main{padding:12px}iframe{height:80vh}}
</style><header><h1>工业情报 · 开发者工具实际运行</h1><p>128 · 微信开发者工具 Linux 适配版 2.02.2609240-2 · 基础库 3.17.6 · 游客模式</p><p>以下是模拟器实际运行截图，连接正式文章与汇总接口。浏览器中展示截图，不能操作小程序；手机真机与微信消息尚未验证。</p><p><a href="/desktop.png" target="_blank">查看开发者工具桌面</a> · <a href="/article.html" target="_blank">文章详情</a> · <a href="/report.html" target="_blank">周报详情</a></p><nav>''' + BUTTONS + '</nav></header><main>' + CARDS + '''</main><script>
document.querySelector('nav').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('active',x===b));document.querySelectorAll('section').forEach(x=>x.hidden=b.dataset.target!=='all'&&x.dataset.page!==b.dataset.target);});
</script></html>'''


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route = urlsplit(self.path).path
        if route == "/":
            data, kind = INDEX.encode(), "text/html; charset=utf-8"
        else:
            name, dot, ext = route.removeprefix("/").rpartition(".")
            if not dot or name not in ALLOWED or ext not in {"png", "html"}:
                self.send_error(404)
                return
            if ext == "png":
                data, kind = (ROOT / f"{name}.png").read_bytes(), "image/png"
            else:
                data = f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{{margin:0;background:#f4f5f7}}img{{display:block;width:100%;max-width:390px;margin:auto}}</style><img alt="开发者工具实际运行截图" src="/{name}.png"></html>'.encode()
                kind = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8772), Handler).serve_forever()
