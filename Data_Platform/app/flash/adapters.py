"""One anonymous navigation per connection. No refresh loop, private APIs or account profiles."""

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

from .models import FlashPlatform, Options

AGENT = "TangFeedResearch"


@dataclass(frozen=True)
class Adapter:
    target: str
    selector: str
    permalink: re.Pattern


ADAPTERS = {
    "eqn": Adapter(
        "https://api.eqn.news/public/v1/news",
        "",
        re.compile(r"https://eqn\.news/monitor/[1-9][0-9]{0,31}"),
    ),
    "cls": Adapter(
        "https://www.cls.cn/telegraph",
        ".f-l.w-894 .c-b.m-b-15.o-h.f-s-16.w-b-a",
        re.compile(r"https://www\.cls\.cn/detail/[0-9]+/?"),
    ),
    "jin10": Adapter(
        "https://www.jin10.com/",
        ".jin-flash_list .jin-flash-item-container.is-normal .jin-flash-item.flash",
        re.compile(r"https://flash\.jin10\.com/detail/[A-Za-z0-9_-]+(?:\.html)?"),
    ),
}


class SourceError(Exception):
    """Only a controlled reason code is written to logs and failure records."""

    def __init__(self, reason: str, retryable: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def check_access(target: str, timeout: int) -> None:
    """Apply the research script's robots and rate checks. Raise SourceError on refusal."""
    parsed = urlsplit(target)
    req = Request(
        f"{parsed.scheme}://{parsed.netloc}/robots.txt", headers={"User-Agent": AGENT + "/1.0"}
    )
    try:
        with build_opener(_NoRedirect).open(req, timeout=timeout) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/plain":
                raise SourceError("robots_format")
            rules = response.read(512001).decode("utf-8-sig")
    except HTTPError as error:
        if error.code in (404, 410):
            return
        raise SourceError(f"robots_http_{error.code}", error.code >= 500) from error
    except UnicodeError as error:
        raise SourceError("robots_format") from error
    parser = RobotFileParser()
    parser.parse(rules.splitlines())
    if len(rules.encode()) > 512000 or re.search(
        r"<html|验证码|captcha|^\s*disallow\s*:[^#\r\n]*\*", rules, re.I | re.M
    ):
        raise SourceError("robots_review")
    for name in (AGENT, "*"):
        if (
            not parser.can_fetch(name, target)
            or parser.crawl_delay(name)
            or parser.request_rate(name)
        ):
            raise SourceError("robots_restricted")


class Reader:
    """Own one headless browser and one bounded, acknowledged DOM queue."""

    def __init__(self, platform: FlashPlatform, options: Options):
        self.platform = platform
        self.options = options
        self.target = ADAPTERS[platform].target
        self.driver = self.browser = self.page = self.observer = None
        self.error = None

    def _guard(self, response) -> None:
        status = response.status
        if status in (401, 403, 429):
            self.error = SourceError(f"http_{status}")
        elif (
            response.request.is_navigation_request()
            and response.frame == self.page.main_frame
            and status >= 300
        ):
            self.error = SourceError(f"navigation_{status}", status >= 500)
        if self.error and not self.page.is_closed():
            self.page.close()

    def _navigate(self, frame) -> None:
        if frame == self.page.main_frame and frame.url != self.target:
            self.error = SourceError("navigation_changed")

    def open(self) -> None:
        """Open the fixed public page or raise a controlled access/network error."""
        from playwright.sync_api import sync_playwright

        check_access(self.target, self.options.connect_seconds)
        self.driver = sync_playwright().start()
        self.browser = self.driver.chromium.launch(
            headless=True,
            executable_path=os.getenv("DP_FLASH_BROWSER") or None,
            timeout=self.options.timeout_seconds * 1000,
        )
        self.page = self.browser.new_page(
            viewport={"width": 1340, "height": 865},
            timezone_id="Asia/Shanghai",
            accept_downloads=False,
            service_workers="block",
        )
        self.page.on("popup", lambda p: p.close())
        self.page.on("response", self._guard)
        self.page.on("framenavigated", self._navigate)
        self.page.set_default_timeout(self.options.timeout_seconds * 1000)
        try:
            response = self.page.goto(self.target, wait_until="domcontentloaded")
            if not response or not response.ok:
                raise SourceError("source_unavailable", True)
            script = Path(__file__).with_name("timeline.js").read_text(encoding="utf-8")
            try:
                self.observer = self.page.evaluate_handle(
                    script, [self.platform, ADAPTERS[self.platform].selector]
                )
            except Exception as error:
                raise SourceError("extractor_init") from error
        except Exception as error:
            if self.error:
                raise self.error from error
            raise
        self._check()

    def _check(self) -> None:
        if self.error:
            raise self.error
        if self.page.is_closed() or not self.browser.is_connected():
            raise SourceError("disconnected", True)
        if self.page.url != self.target:
            raise SourceError("navigation_changed")

    def read(self, snapshot: bool = False, *, wait_ms: int = 0) -> list[dict]:
        """Wait locally for buffered changes or take a snapshot. Raise SourceError on failure."""
        self._check()
        try:
            result = self.observer.evaluate("(h, args) => h.read(...args)", [snapshot, wait_ms])
        except Exception as error:
            self._check()
            raise SourceError("parse_failure", True) from error
        self._check()
        if result["error"]:
            raise SourceError(result["error"], result["error"] == "offline")
        if result["empty_ms"] > self.options.timeout_seconds * 1000:
            raise SourceError("timeline_unrecognized")
        return result["batches"]

    def ack(self, sequence: int) -> None:
        """Forget only batches already spooled by the worker."""
        self.observer.evaluate("(h,n) => h.ack(n)", sequence)

    def close(self) -> None:
        """Release the browser even when navigation or extraction failed."""
        try:
            if self.browser:
                self.browser.close()
        finally:
            if self.driver:
                self.driver.stop()
