"""Short-lived, member-bound requests for explicit WeChat desktop actions only."""

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException

from . import wechat_lookups
from .auth import Actor
from .browser_lookups import _mailbox
from .db import database

PENDING = "wechat_desktop_pending"
FAILURES = {
    "wechat_desktop_busy",
    "weixinmp_login_required",
    "weixinmp_control_unavailable",
    "weixinmp_search_stale",
    "weixinmp_search_limited",
    "weixinmp_verification_required",
    "weixinmp_profile_already_open",
    "weixinmp_account_ambiguous",
    "weixinmp_profile_identity_mismatch",
    "weixinmp_profile_not_rendered",
    "weixinmp_profile_not_refreshed",
    "weixinmp_article_card_missing",
    "weixinmp_latest_unconfirmed",
    "weixinmp_no_exact_account",
    "weixinmp_refresh_failed",
    "wechat_not_found",
}


def enabled(actor: Actor) -> bool:
    """Require both the desktop switch and the exact member binding, independent of V2."""
    return os.getenv("DP_WECHAT_DESKTOP") == "1" and wechat_lookups.authorized(actor)


def _box(scope):
    return _mailbox(("wechat-desktop", *scope))


def _choice(queue, key):
    for row in queue.execute(
        "SELECT url,candidate FROM requests WHERE platform='search' AND state='ok'"
    ):
        for card in json.loads(row["candidate"]):
            if card["wechat_choice_id"] == key:
                return dict(
                    query=json.loads(row["url"])["query"],
                    name=card["display_name"],
                    issuer=card["issuer"],
                )
    raise HTTPException(410, "wechat_choice_expired")


def request_action(
    actor: Actor, key: UUID, value: str, *, select: bool, poll_only: bool
) -> tuple[list[dict], str]:
    """Submit or poll exactly one action. Reject re-used IDs, missing cards and foreign members."""
    if not enabled(actor):
        raise HTTPException(403, "wechat_desktop_disabled")
    if not value.isprintable() or len(value) > (100 if select else 64) or "://" in value:
        raise HTTPException(422, "invalid_search_term")
    action = "select" if select else "search"
    token = str(key)
    with _box((actor.org_id, actor.user_id)) as queue:
        row = queue.execute("SELECT * FROM requests WHERE id=?", (token,)).fetchone()
        if row:
            if row["platform"] != action or json.loads(row["url"])["value"] != value:
                raise HTTPException(409, "identity_conflict")
            if row["state"] in ("pending", "reading"):
                return [], PENDING
            if row["state"] != "ok":
                return [], row["state"]
            return json.loads(row["candidate"]), "ok"
        if poll_only:
            raise HTTPException(410, "wechat_choice_expired")
        request = _choice(queue, token) if select else {"query": value}
        if select and request["name"] != value:
            raise HTTPException(409, "identity_conflict")
        if queue.execute("SELECT 1 FROM requests WHERE state IN ('reading','pending')").fetchone():
            raise HTTPException(409, "wechat_desktop_busy")
        payload = json.dumps(dict(request, id=token, value=value, action=action))
        queue.execute(
            "INSERT INTO requests VALUES (?,?,?,?,'pending',NULL)",
            (token, action, payload, time.time() + 25),
        )
        return [], PENDING


def _claim(queue):
    row = queue.execute(
        """UPDATE requests SET state='reading',expires=?
           WHERE state='pending' AND expires>? RETURNING url""",
        (time.time() + 90, time.time()),
    ).fetchone()
    return json.loads(row["url"]) if row else None


def _finish(queue, scope, reply):
    key = str(UUID(reply["id"]))
    row = queue.execute(
        "SELECT url FROM requests WHERE id=? AND state='reading' AND expires>?",
        (key, time.time()),
    ).fetchone()
    if not row:
        return
    job = json.loads(row["url"])
    state, items = reply["state"], []
    if state == "ok" and job["action"] == "search":
        for card in reply["cards"][:20]:
            items.append(
                dict(
                    platform="wechat",
                    wechat_choice_id=str(uuid4()),
                    display_name=card["name"],
                    issuer=card["issuer"],
                    bio=card["bio"][:500],
                    evidence_kind="wechat_search",
                    identity_status="profile_required",
                    subscribed=None,
                    can_request=False,
                    observed_at=datetime.now(UTC).isoformat(),
                )
            )
        if not items:
            state = "wechat_not_found"
    elif state == "ok":
        if reply["name"] != job["name"] or reply["issuer"] != job["issuer"]:
            raise ValueError("identity_mismatch")
        with database() as db:
            candidate = wechat_lookups._save_profile(
                db, scope, job["name"], reply, issuer=job["issuer"]
            )
            items.append({"candidate_id": str(candidate)})
            ready = [
                dict(id=j["id"], uid=reply["uid"], observed=reply["observed"])
                for j in wechat_lookups._waiting(db, scope)
                if j["external_account_id"] == reply["uid"] and j["account_name"] == reply["name"]
            ]
            if ready:
                wechat_lookups._wake(db, scope, ready)
    elif state not in FAILURES:
        state = "weixinmp_refresh_failed"
    queue.execute(
        "UPDATE requests SET state=?,candidate=?,expires=? WHERE id=?",
        (state, json.dumps(items), time.time() + 120, key),
    )


def main() -> None:
    """Internal Compose entry. Reject an unbound Windows worker before claiming an action."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["claim", "finish"])
    action = parser.parse_args().action
    message = json.loads(sys.stdin.buffer.read(131072))
    member = os.environ["DP_WECHAT_LOOKUP_MEMBER"]
    if os.getenv("DP_WECHAT_DESKTOP") != "1" or message["member"] != member:
        raise ValueError("wechat_desktop_disabled")
    org, user = member.split("/")
    scope = str(UUID(org)), str(UUID(user))
    with _box(scope) as queue:
        if action == "claim":
            print(json.dumps(_claim(queue)))
        else:
            _finish(queue, scope, message["reply"])


if __name__ == "__main__":
    main()
