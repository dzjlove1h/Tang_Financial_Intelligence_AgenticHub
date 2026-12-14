"""Attach a first-party WeChat page to a local collector export without opening a desktop."""

import json
import subprocess
from importlib import import_module
from urllib.parse import parse_qsl, urlencode, urlsplit

from scripts.weixinmp_adapter import MAX_BYTES

verify = import_module(
    "tools.WeixinMp-Python-Collector-Verify-Windows-x64.WeixinMp-Windows-x64.WeixinMpVerify"
)


def reading_export(payload: dict, *, classify_verification: bool = False) -> dict:
    """Return a verified transport payload. The receiving adapter checks account and identity."""
    url = payload.get("url")
    if not isinstance(url, str):
        raise ValueError("canonical_article_link_required")
    canonical = verify.public_article_url(url)
    if len(url) > 2083 or "\r" in url or "\n" in url:
        raise ValueError("canonical_article_link_required")
    if not canonical:
        # Let observation() check the link. Some older local exports omit sn
        # and can still safely retain their desktop text without fetching a page.
        return {**payload, "readingError": "article_body_missing"}
    checksum = dict(parse_qsl(urlsplit(url).query)).get("chksm", "")
    if checksum and "?" in canonical and checksum.isalnum() and len(checksum) <= 256:
        canonical += "&" + urlencode({"chksm": checksum})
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
    except (OSError, subprocess.SubprocessError, ValueError):
        return {**payload, "readingError": "request_failed"}
    if reply["code"] != 200:
        if classify_verification and 300 <= reply["code"] < 400:
            path = (reply.get("target") or "").lower()
            if "captcha" in path or "verify" in path:
                return {**payload, "readingError": "verification_required"}
        return {
            **payload,
            "readingError": "redirect" if 300 <= reply["code"] < 400 else "http_error",
        }
    page = reply.get("page", "")
    if not page or 'id="js_content"' not in page:
        return {**payload, "readingError": "article_body_missing"}
    result = {**payload, "readingPage": page}
    if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_BYTES:
        return {**payload, "readingError": "response_too_large"}
    return result
