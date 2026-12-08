"""Collect attributable public post samples and checkpoint each public index page."""

import argparse
import json
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser

ROOT = Path(__file__).resolve().parents[1]
AGENT = "TangDataPlatform/1.0"
INDEXES = {
    "xoutlier": "https://xoutlier.com/u/",
    "offmedian": "https://offmedian.com/kol/",
}
POST = re.compile(r"https://(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/([0-9]{1,20})/?")


class IndexPage(HTMLParser):
    """Read only public post cards. Quoted cards use different body markup."""

    def __init__(self, index, handle):
        super().__init__()
        self.index = index
        self.handle = handle
        self.card = "tr" if index == "xoutlier" else "article"
        self.active = False
        self.capture = None
        self.posts = {}
        self.next_page = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        href = attrs.get("href") or ""
        if tag in ("a", "link") and "next" in (attrs.get("rel") or "").split() and href:
            self.next_page = href
        if tag == self.card:
            self.active = True
            self.link = None
            self.parts = []
            self.timestamp = None
            self.capture = None
        if not self.active:
            return
        if tag == "time" and not self.timestamp:
            self.timestamp = attrs.get("datetime")
        if tag == "a":
            match = POST.fullmatch(href)
            if match and match[1].casefold() == self.handle.casefold():
                if self.index == "xoutlier" and "post-link" in classes:
                    self.link = match
                    self.capture = "a"
                elif self.index == "offmedian" and attrs.get("data-slot") == "button":
                    self.link = match
        if self.index == "offmedian" and tag == "p" and "text-[15.5px]" in classes:
            self.capture = "p"
        if tag == "br" and self.capture:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.capture:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if self.capture == tag:
            self.parts.append("\n")
            self.capture = None
        if self.active and tag == self.card:
            if self.link:
                text = "".join(self.parts).strip()
                self.posts[self.link[2]] = {
                    "handle": self.link[1],
                    "post_id": self.link[2],
                    "post_url": self.link[0],
                    "public_text": "" if text.lower() == "view post on x" else text,
                    "published_at": self.timestamp,
                }
            self.active = False
            self.capture = None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PublicIndex:
    def __init__(self, base):
        self.base = base
        self.opener = build_opener(NoRedirect())
        self.rules = None
        self.last_request = 0
        self.retry_at = 0

    def read(self, url):
        request = Request(url, headers={"User-Agent": AGENT, "Accept": "text/html, text/plain"})
        with self.opener.open(request, timeout=15) as response:
            data = response.read(8_000_001)
            if len(data) > 8_000_000:
                raise ValueError("response_size_limit")
            return data.decode(response.headers.get_content_charset() or "utf-8", errors="replace")

    def fetch(self, url):
        if time.time() < self.retry_at:
            raise ValueError("index_rate_limited")
        if self.rules is None:
            rules = RobotFileParser()
            try:
                rules.parse(self.read(urljoin(self.base, "/robots.txt")).splitlines())
            except HTTPError as error:
                if error.code != 404:
                    raise
                rules.parse([])
            self.rules = rules
        interval = max(self.rules.crawl_delay(AGENT) or 0, 1)
        for _ in range(3):
            if not self.rules.can_fetch(AGENT, url):
                raise ValueError("robots_disallowed")
            time.sleep(max(0, self.last_request + interval - time.monotonic()))
            self.last_request = time.monotonic()
            try:
                return self.read(url)
            except HTTPError as error:
                if error.code in (429, 503):
                    value = error.headers.get("Retry-After", "60")
                    try:
                        self.retry_at = (
                            time.time() + int(value)
                            if value.isdigit()
                            else parsedate_to_datetime(value).timestamp()
                        )
                    except (TypeError, ValueError, OverflowError):
                        self.retry_at = time.time() + 60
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


def collect(handle, index, client, path, state, max_pages):
    first = client.base + (handle.lower() if index == "offmedian" else handle)
    progress = state["indexes"].setdefault(index, {})
    url = progress.get("resume_url") or first
    visited = set()
    while url:
        if not same_account(url, first):
            raise ValueError("invalid saved account URL")
        progress.update(checked_at=datetime.now(UTC).isoformat(), resume_url=url)
        if url in visited or len(visited) >= max_pages:
            progress["result"] = "pagination_cycle" if url in visited else "page_limit"
            if url in visited:
                progress["resume_url"] = None
            break
        visited.add(url)
        try:
            page = IndexPage(index, handle)
            page.feed(client.fetch(url))
            page.close()
        except (OSError, URLError, HTTPException, ValueError) as error:
            progress["result"] = (
                f"http_{error.code}" if isinstance(error, HTTPError) else str(error)
            )
            break
        for post_id, post in page.posts.items():
            record = state["posts"].setdefault(post_id, {"post_id": post_id, "observations": {}})
            record["observations"][index] = {
                **post,
                "index_url": url,
                "seen_at": progress["checked_at"],
            }
        progress["result"] = "no_next_link" if page.posts else "no_matching_post_cards"
        next_url = urljoin(url, page.next_page) if page.next_page else None
        if next_url and not same_account(next_url, first):
            progress["result"] = "next_link_outside_account"
            next_url = None
        progress["resume_url"] = next_url
        write_json(path, state)
        url = next_url
    write_json(path, state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handle", action="append", help="limit to a handle in the watchlist")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/x-history")
    parser.add_argument("--max-pages", type=int, default=100)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="skip indexes already read through their last public page",
    )
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("--max-pages must be positive")
    watchlist = json.loads((ROOT / "docs/初始关注文档.json").read_text(encoding="utf-8"))
    handles = [item["用户名"] for item in watchlist["平台"]["X"]["账号"]]
    selected = {item.lower() for item in args.handle or handles}
    if selected - {handle.lower() for handle in handles}:
        parser.error("unknown handle")
    args.output.mkdir(parents=True, exist_ok=True)
    clients = {index: PublicIndex(base) for index, base in INDEXES.items()}
    summary = []
    for handle in handles:
        if handle.lower() not in selected:
            continue
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", handle):
            raise ValueError(f"Invalid watchlist handle: {handle!r}")
        path = args.output / f"{handle.lower()}.json"
        state = (
            json.loads(path.read_text(encoding="utf-8"))
            if path.exists()
            else {"handle": handle, "indexes": {}, "posts": {}}
        )
        for index, client in clients.items():
            result = state["indexes"].get(index, {}).get("result")
            if args.resume and result in ("no_next_link", "no_matching_post_cards", "http_404"):
                continue
            collect(handle, index, client, path, state, args.max_pages)
        records = state["posts"].values()
        summary.append(
            {
                "handle": handle,
                "distinct_post_ids": len(state["posts"]),
                "with_public_text": sum(
                    any(obs["public_text"] for obs in row["observations"].values())
                    for row in records
                ),
                "full_history_verified": False,
                "indexes": state["indexes"],
            }
        )
        print(f"{handle}: {len(state['posts'])} distinct post IDs", flush=True)
    # A targeted run does not replace the report for all accounts.
    if selected == {handle.lower() for handle in handles}:
        write_json(args.output / "summary.json", summary)


if __name__ == "__main__":
    main()
