"""Collect attributable public post samples and checkpoint each public index page."""

import argparse
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin

if __package__:
    from .collect_x_media import archive_results, scan_media
    from .x_public_io import ROOT, PublicIndex, followed_x_handles, same_account, write_json
else:  # Preserve the original python scripts/collect_x_history.py command.
    from collect_x_media import archive_results, scan_media
    from x_public_io import ROOT, PublicIndex, followed_x_handles, same_account, write_json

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
                elif self.index == "offmedian" and (
                    attrs.get("data-slot") == "button" or attrs.get("aria-label") == "View on X"
                ):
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
    parser.add_argument("--handle", action="append", help="limit to a followed X handle")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/x-history")
    parser.add_argument("--max-pages", type=int, default=100)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="skip indexes already read through their last public page",
    )
    parser.add_argument(
        "--index-only", action="store_true", help="skip detail and attachment checks"
    )
    parser.add_argument("--references-only", action="store_true", help="skip file downloads")
    args = parser.parse_args()
    if args.max_pages < 1:
        parser.error("--max-pages must be positive")
    handles = followed_x_handles()
    selected = {item.lower() for item in args.handle or handles}
    if selected - {handle.lower() for handle in handles}:
        parser.error("handle is not actively followed")
    args.output.mkdir(parents=True, exist_ok=True)
    clients = {index: PublicIndex(base) for index, base in INDEXES.items()}
    summary = []
    for handle in handles:
        if handle.lower() not in selected or handle.lower() not in followed_x_handles():
            continue
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", handle):
            raise ValueError(f"Invalid database handle: {handle!r}")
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
    complete_list = selected == {handle.lower() for handle in handles}
    if complete_list:
        write_json(args.output / "summary.json", summary)
    if not args.index_only:
        active = set(followed_x_handles())
        report = scan_media(
            args.output,
            [row["handle"] for row in summary if row["handle"].lower() in active],
            complete_list=complete_list,
        )
        if not args.references_only:
            archive_results(
                args.output, report, "archive.json" if complete_list else "archive-selected.json"
            )


if __name__ == "__main__":
    main()
