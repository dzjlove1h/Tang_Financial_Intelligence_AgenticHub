"""Single-container, short-lived rendezvous with the explicitly enabled host browser reader."""

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from psycopg2.extras import Json

from .auth import Actor
from .db import database
from .follow_adapters import SEC, Unavailable

PENDING = "browser_lookup_pending"
FAILURES = {
    "login_required",
    "verification_required",
    "rate_limited",
    "page_unavailable",
    "access_denied",
    "author_mismatch",
    "author_identity_unverified",
    "browser_unavailable",
    "session_busy",
    "cross_origin_redirect",
    "browser_reader_not_configured",
    "network_error",
    "no_matching_users",
    "search_unconfirmed",
    "invalid_search_term",
    "missing_profile_note_link",
}


def authorized(actor: Actor) -> bool:
    """Allow only the configured organization/member pair to request a browser lookup."""
    return f"{actor.org_id}/{actor.user_id}" == os.getenv("DP_BROWSER_LOOKUP_MEMBER")


def session_enabled(platform: str, member: str | None) -> bool:
    """Return the explicit per-platform permission for this local member, never login state."""
    return bool(
        platform in ("x", "douyin")
        and member
        and member == os.getenv("DP_BROWSER_LOOKUP_MEMBER")
        and platform in {p.strip() for p in os.getenv("DP_BROWSER_LOGIN_PLATFORMS", "").split(",")}
    )


def _scope():
    org, user = os.environ["DP_BROWSER_LOOKUP_MEMBER"].split("/")
    return str(UUID(org)), str(UUID(user))


@contextmanager
def _mailbox(scope):
    # Short-lived canonical public locators, bounded search terms and result IDs only.
    key = sha256("/".join(scope).encode()).hexdigest()
    root = Path(gettempdir()) / ("dp-browser-" + key)
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError("reader_directory_unsafe")
    with closing(sqlite3.connect(root / "requests.sqlite")) as queue, queue:
        queue.row_factory = sqlite3.Row
        queue.execute("""CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,platform TEXT,
                 url TEXT UNIQUE,expires REAL,state TEXT,candidate TEXT)""")
        queue.execute("DELETE FROM requests WHERE expires<=?", (time.time(),))
        yield queue


def request_profiles(actor: Actor, platform: str, url: str) -> tuple[list[dict], str]:
    """Poll one public locator. Keep the site's order and scope every candidate to this reader."""
    if not authorized(actor):
        return [], "browser_reader_not_configured"
    scope = _scope()
    if platform == "x" and not session_enabled("x", "/".join(scope)):
        return [], "browser_reader_not_configured"
    with _mailbox(scope) as queue:
        row = queue.execute(
            "SELECT * FROM requests WHERE url=? AND platform=?", (url, platform)
        ).fetchone()
        if not row:
            if queue.execute("SELECT count(*) FROM requests").fetchone()[0] >= 24:
                return [], "reader_busy"
            queue.execute(
                "INSERT INTO requests VALUES(?,?,?,?,'pending',NULL)",
                (str(uuid4()), platform, url, time.time() + 90),
            )
            return [], PENDING
        if row["state"] in ("pending", "reading"):
            return [], PENDING
        if row["state"] != "ok":
            return [], row["state"]
    ids = row["candidate"].split(",")
    with database() as db:
        db.execute(
            """SELECT * FROM data.follow_candidates WHERE id=ANY(%s::uuid[]) AND org_id=%s AND
            user_id=%s AND platform=%s AND expires_at>clock_timestamp()""",
            (ids, *scope, platform),
        )
        rows = {str(r["id"]): r for r in db.fetchall()}
        return (
            ([rows[i] for i in ids], "ok") if len(rows) == len(ids) else ([], "candidate_expired")
        )


def _profile(request, reply):
    uid = reply.get("uid") or ""
    name = str(reply.get("name") or "").strip()
    if not 0 < len(name) <= 250:
        raise Unavailable("author_identity_unverified")
    platform = request["platform"]
    p = dict(
        platform=platform,
        external_account_id=uid,
        display_name=name,
        handle=str(reply.get("handle") or "")[:250] or None,
        bio=str(reply.get("bio") or "")[:1000] or None,
        followers_count=reply.get("followers") if type(reply.get("followers")) is int else None,
        reader="local_browser",
    )
    if platform == "x" and request["url"].startswith("x-search:"):
        handle = p["handle"] or ""
        if not re.fullmatch("[1-9][0-9]{0,19}", uid) or not re.fullmatch(
            "[a-zA-Z0-9_]{1,15}", handle
        ):
            raise Unavailable("author_identity_unverified")
        avatar = reply.get("avatar") or ""
        if re.fullmatch(r"https://pbs\.twimg\.com/profile_images/[A-Za-z0-9_./-]{1,360}", avatar):
            p["avatar_url"] = avatar
        return dict(
            **p,
            home_url="https://x.com/" + handle,
            evidence_kind="user_search",
            reason_code="profile_check_required",
        )
    if platform == "douyin" and re.fullmatch(SEC, uid):
        home = "https://www.douyin.com/user/" + uid
        if request["url"] == home:
            return dict(**p, evidence_kind="profile", reason_code="manual_only", home_url=home)
        if re.fullmatch(r"https://www\.douyin\.com/(?:note|video)/[0-9]{15,20}", request["url"]):
            return dict(
                **p,
                evidence_kind="work",
                reason_code="manual_only",
                home_url=home,
                work_url=request["url"],
            )
    if platform == "xiaohongshu" and re.fullmatch("[a-f0-9]{24}", uid):
        home = "https://www.xiaohongshu.com/user/profile/" + uid
        avatar = urlsplit(reply.get("avatar") or "")
        if (
            avatar.scheme in ("http", "https")
            and re.fullmatch(r"sns-avatar[-a-z0-9]*\.xhscdn\.com", avatar.netloc)
            and re.fullmatch(r"/[A-Za-z0-9_./!-]{1,256}", avatar.path)
        ):
            p["avatar_url"] = avatar._replace(scheme="https", query="", fragment="").geturl()
        if request["url"].startswith("xhs-search:"):
            return dict(
                **p,
                evidence_kind="user_search",
                home_url=home,
                reason_code="profile_check_required",
            )
        key = reply.get("note_id")
        from_note = bool(
            isinstance(key, str)
            and re.fullmatch("[a-f0-9]{24}", key)
            and request["url"] in (home + "/" + key, "https://www.xiaohongshu.com/explore/" + key)
        )
        if request["url"] == home or from_note:
            if reply.get("published"):
                p["latest_published_at"] = datetime.fromisoformat(reply["published"]).isoformat()
            reason = reply.get("reason")
            return dict(
                **p,
                evidence_kind="note_and_profile" if from_note else "profile",
                home_url=home,
                reason_code=reason
                if reason in (None, "latest_unconfirmed")
                else "list_unavailable",
            )
    raise Unavailable("author_mismatch")


def _finish(queue, scope, reply):
    req = queue.execute(
        "SELECT * FROM requests WHERE id=? AND state='reading'", (reply["id"],)
    ).fetchone()
    if not req:
        return
    code = reply["state"]
    candidate = None
    if code == "ok":
        try:
            if req["platform"] == "x" and not session_enabled("x", "/".join(scope)):
                raise Unavailable("browser_reader_not_configured")
            search = (
                req["platform"] == "xiaohongshu" and req["url"].startswith("xhs-search:")
            ) or (req["platform"] == "x" and req["url"].startswith("x-search:"))
            items = reply.get("items") if search else [reply]
            if not isinstance(items, list) or not 1 <= len(items) <= 10:
                raise Unavailable("search_unconfirmed")
            profiles = {}
            for item in items:
                p = _profile(req, item)
                if session_enabled(req["platform"], "/".join(scope)):
                    p["session_bound"] = True
                profiles.setdefault(p["external_account_id"], p)
        except Unavailable as exc:
            code = str(exc)
        else:
            with database() as db:
                db.execute("DELETE FROM data.follow_candidates WHERE expires_at<=now()")
                ids = []
                for p in profiles.values():
                    db.execute(
                        """INSERT INTO data.follow_candidates(org_id,user_id,platform,external_account_id,profile)
                        VALUES(%s,%s,%s,%s,%s) RETURNING id""",
                        (*scope, p["platform"], p["external_account_id"], Json(p)),
                    )
                    ids.append(str(db.fetchone()["id"]))
                candidate = ",".join(ids)
    elif code not in FAILURES:
        code = "page_unavailable"
    queue.execute(
        "UPDATE requests SET state=?,candidate=?,expires=? WHERE id=?",
        (code, candidate, time.time() + (120 if candidate else 15), req["id"]),
    )


def main() -> None:
    """Lease or finish a public lookup from inside the API container. Invalid configuration raises."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("claim", "finish"))
    action = parser.parse_args().action
    scope = _scope()
    reply = json.loads(sys.stdin.buffer.read(65536)) if action == "finish" else None
    with _mailbox(scope) as queue:
        if action == "claim":
            row = queue.execute("""UPDATE requests SET state='reading' WHERE id=(
                SELECT id FROM requests WHERE state='pending' ORDER BY expires LIMIT 1)
                RETURNING id,platform,url""").fetchone()
            member = "/".join(scope)
            job = dict(row, member=member) if row else None
            if job and job["platform"] in ("x", "douyin"):
                job["use_session"] = session_enabled(job["platform"], member)
            print(json.dumps(job))
        else:
            _finish(queue, scope, reply)


if __name__ == "__main__":
    main()
