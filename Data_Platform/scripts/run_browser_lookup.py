"""Resolve explicitly requested public locators in a local headless browser, one at a time."""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

from scripts.douyin_public import work_author

ROOT = Path(__file__).resolve().parents[1]


def _command(action, payload=None):
    process = subprocess.run(
        ["docker", "compose", "exec", "-T", "api", "python", "-m", "app.browser_lookups", action],
        cwd=ROOT,
        capture_output=True,
        input=json.dumps(payload, ensure_ascii=False).encode() if payload else b"",
        timeout=20,
        check=False,
    )
    if process.returncode:
        raise RuntimeError("browser_lookup_not_configured")
    return json.loads(process.stdout) if action == "claim" else None


def _douyin(page, url):
    if re.fullmatch(r"https://www\.douyin\.com/(?:note|video)/[0-9]{15,20}", url):
        return work_author(page, url)
    if not re.fullmatch(r"https://www\.douyin\.com/user/MS4w[A-Za-z0-9_-]{8,156}", url):
        raise ValueError("author_identity_unverified")
    # Match the rendered profile with the public data supplied to that same page.
    replies = []

    def collect(response):
        if (
            response.status == 200
            and response.url.split("?")[0]
            == "https://www.douyin.com/aweme/v1/web/user/profile/other/"
        ):
            replies.append(response)

    page.on("response", collect)
    reply = page.goto(url, wait_until="domcontentloaded")
    if not reply or reply.status != 200:
        raise ValueError("rate_limited" if reply and reply.status == 429 else "page_unavailable")
    header = page.locator('[data-e2e="user-info"]')
    header.first.wait_for(state="visible")
    if header.count() != 1 or page.url.split("?")[0].rstrip("/") != url:
        raise ValueError("author_mismatch")
    visible = header.first.inner_text().strip()
    for response in replies:
        user = response.json().get("user") or {}
        if user.get("sec_uid") != url.rsplit("/", 1)[1]:
            raise ValueError("author_mismatch")
        name = user.get("nickname")
        if name and name in visible:
            return dict(
                uid=user["sec_uid"],
                name=name,
                handle=user.get("unique_id"),
                bio=user.get("signature"),
                followers=user.get("follower_count"),
            )
        raise ValueError("author_mismatch")
    # Server-rendered profiles may have no separate user response. Require the exact canonical
    # destination, a single visible profile header, the account handle and the Works section.
    handle = re.findall(r"(?m)^抖音号[：:]\s*([A-Za-z0-9._-]{1,64})\s*$", visible)
    if len(handle) != 1 or not page.locator('[data-e2e="user-work-tab"]').count():
        raise ValueError("author_identity_unverified")
    name = visible.splitlines()[0].strip()
    if not name or name in {"关注", "粉丝", "获赞", "登录"}:
        raise ValueError("author_identity_unverified")
    return dict(uid=url.rsplit("/", 1)[1], name=name, handle=handle[0])


def resolve(job: dict) -> dict:
    """Return public identity fields or a safe reason. Never open an interactive window."""
    try:
        if job["platform"] == "x":
            from scripts.x_session import search_accounts as x_search

            if not job.get("use_session") or not job["url"].startswith("x-search:"):
                raise ValueError("browser_reader_not_configured")
            return dict(
                state="ok", items=x_search(job["member"], job["url"].removeprefix("x-search:"))
            )
        if job["platform"] == "xiaohongshu":
            from scripts.xiaohongshu_session import resolve_profile, search_accounts

            if job["url"].startswith("xhs-search:"):
                return dict(
                    state="ok",
                    items=search_accounts(job["member"], job["url"].removeprefix("xhs-search:")),
                )

            return dict(state="ok", **resolve_profile(job["member"], job["url"]))
        if job["platform"] != "douyin":
            raise ValueError("author_identity_unverified")
        if job.get("use_session"):
            from scripts.platform_session import check_page, reader_page

            with reader_page("douyin", job["member"]) as page:
                try:
                    result = _douyin(page, job["url"])
                finally:
                    check_page("douyin", page)
                return dict(state="ok", **result)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(timezone_id="Asia/Shanghai")
            page.set_default_timeout(20000)
            try:
                result = _douyin(page, job["url"])
            except BrowserError:
                if re.search("安全验证|验证码", page.title()):
                    return {"state": "verification_required"}
                return {"state": "page_unavailable"}
            finally:
                browser.close()
        return dict(state="ok", **result)
    except ValueError as exc:
        code = str(exc)
        return {"state": code if code.isascii() and code.isidentifier() else "page_unavailable"}
    except (BrowserError, OSError, KeyError, TypeError, AttributeError):
        return {"state": "browser_unavailable"}


def main() -> None:
    """Run until stopped or serve one request. A missing Compose binding stops the reader."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    while True:
        try:
            job = _command("claim")
            if job:
                result = resolve(job)
                _command("finish", dict(id=job["id"], **result))
                print(result["state"], flush=True)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            print("browser_lookup_unavailable", file=sys.stderr, flush=True)
            if args.once:
                raise SystemExit(1) from None
        if args.once:
            return
        time.sleep(3)


if __name__ == "__main__":
    main()
