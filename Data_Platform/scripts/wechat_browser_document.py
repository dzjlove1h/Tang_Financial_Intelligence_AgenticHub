"""Isolated, visible first-party document reader. Only the operator handles verification."""

import asyncio
import json
import sys
from collections.abc import Callable
from urllib.parse import urlsplit

from scripts.wechat_articles import article_id
from scripts.wechat_response import MAX_PAGE, public_link, validate_page

HOST = "mp.weixin.qq.com"
CHALLENGE = "/mp/wappoc_appmsgcaptcha"


def _send(event: str, **details: int | str) -> None:
    line = json.dumps(dict(event=event, **details), ensure_ascii=True)
    sys.stdout.buffer.write(line.encode("ascii") + b"\n")
    sys.stdout.buffer.flush()


async def read_document(page, url: str, notify: Callable = _send) -> bytes:
    """Wait for the requested top-level response. Raise ValueError on cancellation or mismatch."""
    target = public_link(url)
    queue = asyncio.Queue()
    waiting = False

    def document(response):
        if response.request.resource_type == "document" and response.frame == page.main_frame:
            queue.put_nowait(response)

    def closed(_page):
        queue.put_nowait(None)

    def pause() -> None:
        nonlocal waiting
        if not waiting:
            waiting = True
            notify("verification_waiting")

    page.on("response", document)
    page.on("close", closed)
    page.on("crash", closed)
    try:
        # Listen before navigation. Only the main document is considered, never
        # verification frames, page scripts, browser storage, or a DOM export.
        await page.goto(target, wait_until="commit", timeout=45000)
        while True:
            response = await queue.get()
            if response is None:
                raise ValueError("verification_cancelled")
            location = urlsplit(response.url)
            if location.scheme != "https" or location.netloc != HOST:
                raise ValueError("browser_unexpected_origin")
            if 300 <= response.status < 400:
                continue
            if response.status != 200:
                raise ValueError(f"browser_http_{response.status}")
            if location.path == CHALLENGE:
                pause()
                continue
            if location.path not in {"/s", "/s/index.html"} and not location.path.startswith("/s/"):
                raise ValueError("browser_unexpected_document")
            # Long URLs sometimes resolve to a short canonical article. The
            # full signed identity, title, publisher and time are checked again
            # by the normal pipeline before permitting any write.
            actual = article_id(response.url)
            if not actual or (location.path == "/s" and actual != article_id(target)):
                raise ValueError("article_identity_mismatch")
            if response.request.method != "GET":
                raise ValueError("browser_unexpected_document")
            mime = (await response.header_value("content-type") or "").split(";")[0].strip()
            if mime.lower() not in {"text/html", "application/xhtml+xml"}:
                raise ValueError("browser_unexpected_document")
            length = await response.header_value("content-length")
            if length and length.isdigit() and int(length) > MAX_PAGE:
                raise ValueError("response_too_large")
            data = await response.body()
            if len(data) > MAX_PAGE:
                raise ValueError("response_too_large")
            try:
                validate_page(data.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise ValueError("article_encoding_invalid") from exc
            except ValueError as exc:
                if str(exc) != "verification_required":
                    raise
                pause()
                continue
            return data
    finally:
        page.remove_listener("response", document)
        page.remove_listener("close", closed)
        page.remove_listener("crash", closed)


async def serve() -> None:
    """Receive public article URLs through private pipes. A batch owns one temporary context."""
    from playwright.async_api import Error, async_playwright
    from playwright.async_api import TimeoutError as NavigationTimeout

    async with async_playwright() as runtime:
        browser = await runtime.chromium.launch(
            headless=False, channel="msedge" if sys.platform == "win32" else None
        )
        try:
            context = await browser.new_context(accept_downloads=False, no_viewport=True)
            page = await context.new_page()
            while line := await asyncio.to_thread(sys.stdin.buffer.readline, 16384):
                try:
                    command = json.loads(line)
                    seconds = int(command["timeout"])
                    if not 15 <= seconds <= 3600:
                        raise ValueError("verification_timeout_invalid")
                    data = await asyncio.wait_for(read_document(page, command["url"]), seconds)
                    _send("article_received", size=len(data))
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
                    del data
                except NavigationTimeout:
                    _send("failed", error="browser_navigation_timeout")
                    return
                except TimeoutError:
                    _send("failed", error="verification_timeout")
                    return
                except Error:
                    code = "verification_cancelled" if page.is_closed() else "browser_read_failed"
                    _send("failed", error=code)
                    return
                except ValueError as exc:
                    code = str(exc)
                    _send("failed", error=code if code.isidentifier() else "browser_read_failed")
                    return
        finally:
            await browser.close()


if __name__ == "__main__":
    if sys.stdout.isatty() or sys.stdin.isatty():
        raise SystemExit("Use scripts/repair-wechat.ps1 --verify-in-browser")
    try:
        asyncio.run(serve())
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    except Exception:
        # Browser exceptions can contain URLs, headers or local paths.
        _send("failed", error="browser_runtime_unavailable")
        sys.exit(2)
