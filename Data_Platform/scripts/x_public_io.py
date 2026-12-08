"""Shared HTTP access and atomic checkpoints for the X public collectors."""

import json
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

ROOT = Path(__file__).resolve().parents[1]
AGENT = "TangDataPlatform/1.0"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PublicIndex:
    def __init__(self, base, min_interval=1):
        self.base = base
        self.opener = build_opener(NoRedirect())
        self.rules = None
        self.last_request = 0
        self.retry_at = 0
        self.min_interval = min_interval
        self.rate_lock = Lock()

    def read(self, url):
        request = Request(url, headers={"User-Agent": AGENT, "Accept": "text/html, text/plain"})
        with self.opener.open(request, timeout=15) as response:
            data = response.read(8_000_001)
            if len(data) > 8_000_000:
                raise ValueError("response_size_limit")
            return data.decode(response.headers.get_content_charset() or "utf-8", errors="replace")

    def request_interval(self, url):
        if self.rules is None:
            rules = RobotFileParser()
            try:
                rules.parse(self.read(urljoin(self.base, "/robots.txt")).splitlines())
            except HTTPError as error:
                if error.code != 404:
                    raise
                rules.parse([])
            # RobotFileParser uses the first match. Prefer the longest matching
            # path, with Allow winning ties (RFC 9309 section 2.2.2).
            for entry in [*rules.entries, rules.default_entry]:
                if entry is not None:
                    entry.rulelines.sort(
                        key=lambda rule: (len(rule.path), rule.allowance), reverse=True
                    )
            self.rules = rules
        if not self.rules.can_fetch(AGENT, url):
            raise ValueError("robots_disallowed")
        rate = self.rules.request_rate(AGENT)
        return max(
            self.rules.crawl_delay(AGENT) or 0,
            self.min_interval,
            rate.seconds / rate.requests if rate and rate.requests else 0,
        )

    def wait_for_slot(self, url):
        with self.rate_lock:
            interval = self.request_interval(url)
        while True:
            with self.rate_lock:
                now = time.monotonic()
                delay = max(self.retry_at - time.time(), self.last_request + interval - now)
                if delay <= 0:
                    self.last_request = now
                    return
            time.sleep(min(30, delay))

    def fetch(self, url):
        for _ in range(3):
            self.wait_for_slot(url)
            try:
                return self.read(url)
            except HTTPError as error:
                if error.code in (429, 503):
                    value = error.headers.get("Retry-After", "60")
                    try:
                        deadline = (
                            time.time() + int(value)
                            if value.isdigit()
                            else parsedate_to_datetime(value).timestamp()
                        )
                    except (TypeError, ValueError, OverflowError):
                        deadline = time.time() + 60
                    with self.rate_lock:
                        self.retry_at = max(deadline, self.retry_at)
                    raise
                if error.code not in (301, 302, 307, 308) or not error.headers.get("Location"):
                    raise
                target = urljoin(url, error.headers["Location"])
                if not same_account(target, url):
                    raise ValueError("redirect_outside_account") from error
                url = target
        raise ValueError("redirect_limit")


def same_account(url, first):
    link, account = urlsplit(url), urlsplit(first)
    return (link.scheme, link.netloc, link.path.lower().rstrip("/")) == (
        account.scheme,
        account.netloc,
        account.path.lower().rstrip("/"),
    )


def write_json(path, value):
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")
    Path(file.name).replace(path)


def followed_x_handles():
    """Return distinct active X accounts followed by at least one member."""
    import psycopg2

    with psycopg2.connect(connect_timeout=4) as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT DISTINCT lower(a.handle)
              FROM data.source_accounts a
              JOIN data.sources s ON s.account_id = a.id
              JOIN data.source_subscriptions sub ON sub.source_id = s.id
             WHERE a.platform = 'x'
               AND a.handle ~ '^[A-Za-z0-9_]{1,15}$'
               AND s.business_status = 'active'
               AND sub.is_following
             ORDER BY lower(a.handle)
            """
        )
        return [row[0] for row in cursor.fetchall()]
