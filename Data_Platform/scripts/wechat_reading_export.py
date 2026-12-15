"""Fetch an already known public article URL. No search, account session or desktop interaction."""

import json
import subprocess
from importlib import import_module

from scripts.wechat_response import public_link, validate_page
from scripts.weixinmp_adapter import MAX_BYTES

# Reuse only the existing, redirect-disabled public HTTP transport.
verify = import_module(
    "tools.WeixinMp-Python-Collector-Verify-Windows-x64.WeixinMp-Windows-x64.WeixinMpVerify"
)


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
    validate_page(page)
    return page


def reading_export(payload: dict, *, classify_verification: bool = False) -> dict:
    """Preserve the existing worker envelope. Identity is checked before accepting the page."""
    url = payload.get("url")
    if not isinstance(url, str) or len(url) > 2083 or "\r" in url or "\n" in url:
        raise ValueError("canonical_article_link_required")
    if not url.startswith("https://"):
        return {**payload, "readingError": "article_body_missing"}
    try:
        page = request_page(url)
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
