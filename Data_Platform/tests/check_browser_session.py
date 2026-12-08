"""Browser integration check with an isolated Chrome profile and local site responses."""

import json
import os
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "browser" / "session-collector"
AUTHOR = "5c0b18e451783a1a71a24960"
NOTE = "6b12ea77000000000b039e75"
ORIGIN = "https://www.xiaohongshu.com"


def response(path, cookie):
    """Serve login, a profile and one note using a browser-managed test cookie."""
    if "demo=yes" not in cookie:
        html = """<div class="login-container">扫码登录<button onclick="document.cookie='demo=yes;path=/';location.reload()">完成登录</button></div>"""
    elif "/user/profile/" in path:
        html = f'<section class="note-item"><a href="/explore/{NOTE}">测试笔记</a></section>'
    else:
        html = f'<div id="noteContainer"><div class="author-wrapper"><a href="/user/profile/{AUTHOR}">作者</a></div><h1 id="detail-title">标题</h1><div id="detail-desc">正文</div></div>'
    return html.encode()


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(response(self.path, self.headers.get("Cookie", "")))


def main():
    """Exercise a login pause, authenticated continuation, replay and JSON download."""
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        Thread(target=server.serve_forever, daemon=True).start()
        local = f"http://127.0.0.1:{server.server_port}"
        ext = Path(folder) / "extension"
        ext.mkdir()
        for file in EXTENSION.iterdir():
            fixture = file.read_text("utf-8").replace(ORIGIN, local)
            if file.name == "manifest.json":
                fixture = fixture.replace(local, "http://127.0.0.1")
            (ext / file.name).write_text(fixture, encoding="utf-8")
        ctx = pw.chromium.launch_persistent_context(
            Path(folder) / "profile",
            channel="chromium",
            executable_path=os.getenv("TEST_CHROMIUM") or None,
            headless=True,
            args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"],
        )
        try:
            worker = (
                ctx.service_workers[0]
                if ctx.service_workers
                else ctx.wait_for_event("serviceworker")
            )
            page = ctx.new_page()
            page.goto(worker.url.rsplit("/", 1)[0] + "/collector.html")
            page.locator("#limit").fill("1")
            page.locator("#start").click()
            page.get_by_text("请在小红书标签页完成登录", exact=False).wait_for()
            login = next(tab for tab in ctx.pages if local in tab.url)
            login.get_by_text("完成登录").click()
            page.get_by_text("达到本轮上限，已新增 1 篇").wait_for()
            page.reload()
            page.locator("#start").click()
            page.get_by_text("本轮浏览结束，新增 0 篇，累计保存 1 篇").wait_for()
            with page.expect_download() as download:
                page.locator("#save").click()
            data = json.loads(Path(download.value.path()).read_text("utf-8"))
            assert data["author_id"] == AUTHOR
            assert data["posts"][NOTE]["observations"]["xiaohongshu"]["body_text"] == "正文"
            assert "demo=yes" not in json.dumps(data)
            print("PASS login, resume, replay and export")
        except Exception:
            print("Collector status:", ascii(page.locator("#status").inner_text()), flush=True)
            raise
        finally:
            ctx.close()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
