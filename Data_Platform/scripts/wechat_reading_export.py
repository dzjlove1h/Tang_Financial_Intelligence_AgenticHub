"""Fetch a known article URL, with optional operator verification in an isolated web browser."""

import json
import os
import subprocess
import threading
import time
from contextlib import closing
from importlib import import_module

from scripts.wechat_interactive import ArticleBrowser, progress
from scripts.wechat_response import public_link, validate_page
from scripts.weixinmp_adapter import MAX_BYTES

# Reuse only the existing, redirect-disabled public HTTP transport.
verify = import_module(
    "tools.WeixinMp-Python-Collector-Verify-Windows-x64.WeixinMp-Windows-x64.WeixinMpVerify"
)
_OPERATOR = threading.Lock()


def _operator_read(url: str) -> str:
    # The worker has a finite lease. Include time spent waiting behind another
    # article in this budget. No database transaction is held while waiting.
    try:
        timeout = int(os.getenv("DP_WECHAT_VERIFICATION_TIMEOUT", "180"))
    except ValueError as exc:
        raise ValueError("verification_required") from exc
    if not 15 <= timeout <= 300:
        raise ValueError("verification_required")
    deadline = time.monotonic() + timeout
    if not _OPERATOR.acquire(timeout=timeout):
        raise ValueError("verification_required")
    try:
        remaining = round(deadline - time.monotonic())
        if remaining < 15:
            raise ValueError("verification_required")
        with closing(ArticleBrowser()) as browser:
            progress("browser_opening", None)
            page = browser.read(url, remaining, lambda event: progress(event, None))
            progress("article_received", None)
            return page
    except ValueError as exc:
        # Preserve the existing non-retryable queue result. Closing the window
        # must not trigger three more popups through the transport retry path.
        progress("browser_stopped", None)
        raise ValueError("verification_required") from exc
    finally:
        _OPERATOR.release()


def _worker_page(url: str, interactive_queue: bool) -> str | dict[str, str]:
    try:
        return request_page(url)
    except ValueError as exc:
        if (
            interactive_queue
            and str(exc) == "verification_required"
            and os.getenv("DP_WECHAT_VERIFY_IN_BROWSER") == "1"
        ):
            # The private queue forwards only readingPage to the store. Keep
            # the transport with this document, including across a parse retry.
            # The ordinary HTTP and legacy export contracts remain plain text.
            return {"source": "browser", "html": _operator_read(url)}
        raise


def request_page(url: str, evidence: dict | None = None) -> str:
    """Fetch one public document. Reject redirects and invalid 200s with code-only ValueError."""
    canonical = public_link(url)
    try:
        response = subprocess.run(
            [
                verify.shell_path(),
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                verify.FETCH_PAGE,
            ],
            input=canonical + "\n",
            encoding="utf-8",
            capture_output=True,
            timeout=25,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        reply = json.loads(response.stdout)
        status = int(reply["code"])
    except (OSError, subprocess.SubprocessError, TypeError, ValueError, KeyError) as exc:
        raise ValueError("request_failed") from exc
    path = str(reply.get("target") or "").lower()
    challenge = "captcha" in path or "verify" in path
    if evidence is not None:
        evidence["http_status"] = status
        if 300 <= status < 400:
            evidence["redirect"] = "verification" if challenge else "other"
    if 300 <= status < 400:
        raise ValueError("verification_required" if challenge else "redirect")
    if status != 200:
        raise ValueError(f"http_{status}")
    page = reply.get("page") or ""
    try:
        validate_page(page)
    except ValueError as error:
        if str(error) == "article_body_missing" and evidence is not None:
            # Notice pages are not article snapshots. Retain a code, never the
            # untrusted page, its links, query parameters or inline scripts.
            if "该公众号已迁移" in page and "js_access_msg" in page:
                evidence["notice"] = "account_moved"
            elif "该内容已被发布者删除" in page or "该内容已被作者删除" in page:
                evidence["notice"] = "publisher_deleted"
            elif "此内容因违规无法查看" in page:
                evidence["notice"] = "publisher_restricted"
        raise
    return page


def reading_export(payload: dict, *, classify_verification: bool = False) -> dict:
    """Preserve the existing worker envelope. Identity is checked before accepting the page."""
    url = payload.get("url")
    if not isinstance(url, str) or len(url) > 2083 or "\r" in url or "\n" in url:
        raise ValueError("canonical_article_link_required")
    if not url.startswith("https://"):
        return {**payload, "readingError": "article_body_missing"}
    try:
        page = _worker_page(url, classify_verification)
    except ValueError as exc:
        error = str(exc)
        if error.startswith("http_"):
            error = "http_error"
        elif error == "verification_required" and not classify_verification:
            error = "redirect"
        elif error in {
            "article_page_invalid",
            "article_page_truncated",
            "article_encoding_invalid",
            "canonical_article_link_required",
        }:
            error = "article_body_missing"
        return {**payload, "readingError": error}
    result = {**payload, "readingPage": page}
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_BYTES:
        return {**payload, "readingError": "response_too_large"}
    return result
