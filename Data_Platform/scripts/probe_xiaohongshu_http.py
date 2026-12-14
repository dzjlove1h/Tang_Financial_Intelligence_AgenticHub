"""Read one Xiaohongshu profile or note using its ordinary HTTPS page."""

import argparse
import getpass
import json
import os
import re
import sys
import warnings
from datetime import UTC, datetime
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, build_opener

from scripts.x_public_io import AGENT, ROOT, NoRedirect, write_json

ORIGIN = "https://www.xiaohongshu.com"
AUTHOR = "5c0b18e451783a1a71a24960"
SAMPLE = f"{ORIGIN}/explore/69f80c0100000000380353f0"
NATIVE_ID = r"[0-9a-f]{24}"
STATE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(.*?)</script\s*>", re.DOTALL)
JS_LITERAL = re.compile(r'"(?:[^"\\]|\\.)*"|\bundefined\b|\bnew (?:Set|Map)\(\s*\[\s*\]\s*\)')


def target_note(url: str, author: str) -> str | None:
    """Return the note ID, or None for the selected profile. Raise ValueError on other URLs."""
    link = urlsplit(url)
    if (link.scheme, link.netloc) != ("https", "www.xiaohongshu.com"):
        raise ValueError("expected_xiaohongshu_https_url")
    path = link.path.rstrip("/")
    profile = f"/user/profile/{author}"
    if path == profile:
        return None
    match = re.fullmatch(rf"(?:/explore|/discovery/item|{profile})/({NATIVE_ID})", path)
    if not match:
        raise ValueError("expected_note_or_selected_profile")
    return match[1]


def page_state(html: str) -> dict:
    """Decode serialized page data, leaving string values intact. Return an empty dict if absent."""
    match = STATE.search(html)
    if not match:
        return {}
    payload = JS_LITERAL.sub(
        lambda token: token[0] if token[0].startswith('"') else "null",
        match[1].strip().removesuffix(";"),
    )
    data = json.loads(payload)
    return data if isinstance(data, dict) else {}


def media_urls(values: list) -> list[str]:
    """Return de-duplicated web addresses from the media fields."""
    return list(
        dict.fromkeys(
            "https:" + url if url.startswith("//") else url
            for url in values
            if isinstance(url, str) and url.startswith(("https://", "http://", "//"))
        )
    )


def publication_time(value: object) -> str | None:
    """Return an explicit Unix publication time in UTC. Reject absent or invalid values."""
    if type(value) is not int:
        return None
    if 1_000_000_000_000 <= value < 10_000_000_000_000:
        value = value / 1000
    if not 1_000_000_000 <= value < 10_000_000_000:
        return None
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="milliseconds")


def note_observation(note: dict, note_id: str) -> dict:
    """Read detail text and media references from an already matched note."""
    images = [image.get("urlDefault") or image.get("url") for image in note.get("imageList") or []]
    video = note.get("video") or {}
    streams = (video.get("media") or {}).get("stream") or {}
    videos = [stream.get("masterUrl") for group in streams.values() for stream in group or []]
    return {
        "source_url": f"{ORIGIN}/explore/{note_id}",
        "title": note.get("title") or "",
        "body_text": note.get("desc") or "",
        "published_at": publication_time(note.get("time")),
        "images": media_urls(images),
        "videos": media_urls(videos),
        "has_video_player": bool(video) or note.get("type") == "video",
        "observed_at": datetime.now(UTC).isoformat(),
    }


def request_page(url: str, cookie: str) -> tuple[dict, int]:
    """Request one page and return decoded data or a sanitized failure status."""
    link = urlsplit(url)
    if (link.scheme, link.netloc) != ("https", "www.xiaohongshu.com"):
        raise ValueError("expected_xiaohongshu_https_url")
    headers = {"User-Agent": AGENT, "Accept": "text/html"}
    if cookie:
        if not all(32 <= ord(char) <= 126 for char in cookie):
            raise ValueError("invalid_cookie_header")
        headers["Cookie"] = cookie
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=15) as reply:
            data = reply.read(8_000_001)
            if len(data) > 8_000_000:
                return {"state": "response_too_large"}, reply.status
            try:
                return page_state(data.decode("utf-8", errors="replace")), reply.status
            except ValueError:
                return {"state": "invalid_page_data"}, reply.status
    except HTTPError as error:
        with error:
            target = urlsplit(urljoin(ORIGIN, error.headers.get("Location", "")))
            if error.code in (401, 403, 429):
                return {
                    "state": {401: "login_required", 403: "access_denied", 429: "rate_limited"}[
                        error.code
                    ]
                }, error.code
            if 300 <= error.code < 400:
                if (target.scheme, target.netloc) != ("https", "www.xiaohongshu.com"):
                    return {"state": "cross_origin_redirect"}, error.code
                if target.path.rstrip("/") == "/login":
                    return {"state": "login_required"}, error.code
                code = parse_qs(target.query).get("errorCode", [""])[0]
                if target.path.startswith("/404/"):
                    result = {"state": "platform_error"}
                    if re.fullmatch(r"[0-9]{1,12}", code):
                        result["platform_code"] = code
                    return result, error.code
            return {"state": "redirect" if 300 <= error.code < 400 else "http_error"}, error.code
    except OSError:
        return {"state": "network_error"}, 0


def profile_notes(page: dict) -> dict[str, str]:
    """Return first-page note IDs and their published link tokens in page order."""
    notes = {}
    for batch in (page.get("user") or {}).get("notes") or []:
        for row in batch if isinstance(batch, list) else [batch]:
            if not isinstance(row, dict):
                continue
            card = row.get("noteCard")
            if not isinstance(card, dict):
                card = {}
            key = row.get("id") or row.get("noteId") or card.get("noteId") or card.get("id")
            if isinstance(key, str) and re.fullmatch(NATIVE_ID, key):
                token = row.get("xsecToken") or card.get("xsecToken")
                if not notes.get(key):
                    notes[key] = token if isinstance(token, str) else ""
    return notes


def latest_note(page: dict, author: str) -> str:
    """Rank profile notes by publication, never by pin or cached order. Raise ValueError if uncertain."""
    times = {}
    for batch in (page.get("user") or {}).get("notes") or []:
        for row in batch if isinstance(batch, list) else [batch]:
            if not isinstance(row, dict):
                continue
            card = row.get("noteCard") or {}
            key = row.get("id") or row.get("noteId") or card.get("noteId") or card.get("id")
            if not isinstance(key, str) or not re.fullmatch(NATIVE_ID, key):
                continue
            if (card.get("user") or {}).get("userId", author) != author:
                raise ValueError("author_mismatch")
            stamp = publication_time(card.get("time") or row.get("time"))
            if not stamp or times.get(key, stamp) != stamp:
                raise ValueError("latest_unconfirmed")
            times[key] = stamp
    if not times or list(times.values()).count(max(times.values())) != 1:
        raise ValueError("latest_unconfirmed")
    return max(times, key=times.get)


def checked_page(url: str, cookie: str) -> tuple[dict, dict]:
    """Return decoded data and public status without exposing request credentials."""
    page, status = request_page(url, cookie)
    if not 200 <= status < 300 or page.get("state") in ("invalid_page_data", "response_too_large"):
        return {}, {**page, "http_status": status}
    return page, {"http_status": status, "state": "page_has_no_selected_content"}


def fetch_note(url: str, author: str, cookie: str) -> tuple[dict, dict | None]:
    """Receive an observation only when the author and note both match the request."""
    if not re.fullmatch(NATIVE_ID, author):
        raise ValueError("invalid_author_id")
    note_id = target_note(url, author)
    if note_id is None:
        raise ValueError("expected_note_url")
    page, result = checked_page(url, cookie)
    detail = (page.get("note") or {}).get("noteDetailMap") or {}
    note = (detail.get(note_id) or {}).get("note")
    if not note:
        return result, None
    if note.get("noteId", note_id) != note_id or (note.get("user") or {}).get("userId") != author:
        return {**result, "state": "author_mismatch"}, None
    observation = note_observation(note, note_id)
    result = {
        **result,
        "state": "note_detail",
        "note_id": note_id,
        "title": observation["title"],
        "text_chars": len(observation["body_text"]),
        "image_urls": len(observation["images"]),
        "video_urls": len(observation["videos"]),
        "has_video_player": observation["has_video_player"],
    }
    return result, observation


def checkpoint(author: str, observations: dict[str, dict]) -> dict:
    """Build a checkpoint compatible with the existing browser and HTTP importer."""
    return {
        "platform": "xiaohongshu",
        "author_id": author,
        "posts": {
            key: {"post_id": key, "observations": {"xiaohongshu": item}}
            for key, item in observations.items()
        },
    }


def probe(url: str, author: str, cookie: str, save: bool = False) -> dict:
    """Check authorized read access. Save only a matching note when requested."""
    if not re.fullmatch(NATIVE_ID, author):
        raise ValueError("invalid_author_id")
    note_id = target_note(url, author)
    if note_id is None:
        page, result = checked_page(url, cookie)
        if result["state"] != "page_has_no_selected_content":
            return result
        ids = list(profile_notes(page))
        return {**result, "state": "profile_notes" if ids else result["state"], "note_ids": ids}
    result, observation = fetch_note(url, author, cookie)
    if save and observation is not None:
        file = ROOT / ".local" / "xiaohongshu-http" / author / f"{note_id}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        write_json(file, checkpoint(author, {note_id: observation}))
        result["file"] = file.relative_to(ROOT).as_posix()
    return result


def main() -> int:
    """Run a single probe and signal content availability with the exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default=SAMPLE)
    parser.add_argument("--author-id", default=AUTHOR)
    parser.add_argument(
        "--prompt-cookie", action="store_true", help="read the Cookie header privately"
    )
    parser.add_argument(
        "--save", action="store_true", help="save a matching note as an importable JSON file"
    )
    args = parser.parse_args()
    try:
        target_note(args.url, args.author_id)
        if args.prompt_cookie and not sys.stdin.isatty():
            raise ValueError("cookie_prompt_requires_an_interactive_terminal")
        cookie = os.getenv("DP_XHS_COOKIE", "")
        if args.prompt_cookie:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                cookie = getpass.getpass("Xiaohongshu Cookie: ")
        result = probe(args.url, args.author_id, cookie.strip(), args.save)
    except (ValueError, OSError, EOFError, getpass.GetPassWarning):
        print(json.dumps({"state": "invalid_input_or_unavailable_output"}))
        return 2
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["state"] in ("profile_notes", "note_detail") else 1


if __name__ == "__main__":
    raise SystemExit(main())
