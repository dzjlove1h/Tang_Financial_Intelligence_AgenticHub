"""Member-scoped, short-lived requests for the opt-in Windows profile reader."""

import argparse
import json
import os
import re
import sys
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import UUID

from psycopg2.extras import Json

from .auth import Actor
from .db import database


def authorized(actor: Actor) -> bool:
    """Return whether this exact org/member pair is allowed to consult the host cache."""
    return f"{actor.org_id}/{actor.user_id}" == os.getenv("DP_WECHAT_LOOKUP_MEMBER")


def request_profile(actor: Actor, name: str) -> tuple[dict | None, str]:
    """Queue or poll one exact name. Database failures propagate. No client accepts a supplied ID."""
    if not authorized(actor):
        return None, "wechat_reader_not_configured"
    if len(name) > 100 or not name.isprintable():
        return None, "exact_name_required"
    with database() as db:
        db.execute("DELETE FROM data.wechat_profile_requests WHERE expires_at<=now()")
        db.execute(
            """INSERT INTO data.wechat_profile_requests(org_id,user_id,account_name)
             VALUES(%s,%s,%s) ON CONFLICT(org_id,user_id,account_name)
             DO UPDATE SET account_name=excluded.account_name RETURNING state,candidate_id""",
            (actor.org_id, actor.user_id, name),
        )
        job = db.fetchone()
        if job["state"] in ("reading", "pending"):
            return None, "wechat_lookup_pending"
        if job["state"] != "ok":
            return None, job["state"]
        db.execute(
            """SELECT * FROM data.follow_candidates WHERE id=%s AND org_id=%s AND user_id=%s
                  AND expires_at>clock_timestamp() AND platform='wechat'""",
            (job["candidate_id"], actor.org_id, actor.user_id),
        )
        row = db.fetchone()
        return row, "ok" if row else "candidate_expired"


def _claim(db, scope):
    db.execute("DELETE FROM data.wechat_profile_requests WHERE expires_at<=now()")
    db.execute("DELETE FROM data.follow_candidates WHERE platform='wechat' AND expires_at<=now()")
    db.execute(
        """UPDATE data.wechat_profile_requests SET state='reading' WHERE id=(
        SELECT id FROM data.wechat_profile_requests WHERE state='pending'
        AND org_id=%s AND user_id=%s AND expires_at>clock_timestamp()
        ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,account_name""",
        scope,
    )
    return db.fetchone()


def _finish(db, scope, reply):
    key = str(UUID(reply["id"]))
    db.execute(
        """SELECT account_name FROM data.wechat_profile_requests
        WHERE id=%s AND org_id=%s AND user_id=%s AND state='reading'
        AND expires_at>clock_timestamp() FOR UPDATE""",
        (key, *scope),
    )
    pending = db.fetchone()
    if not pending:
        return
    code = reply["state"]
    candidate = None
    if code == "ok":
        uid = reply["uid"]
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", uid)
            or pending["account_name"] != reply["name"]
        ):
            raise ValueError("identity_mismatch")
        stamp = datetime.fromtimestamp(int(reply["observed"]), UTC)
        age = (datetime.now(UTC) - stamp).total_seconds()
        if age < 0:
            raise ValueError("invalid_observation")
        avatar = reply.get("avatar") or ""
        url = urlsplit(avatar)
        safe = (
            url.scheme == "https"
            and url.netloc in {"wx.qlogo.cn", "mmbiz.qpic.cn", "wx.qpic.cn"}
            and not url.query
            and not url.fragment
        )
        profile = dict(
            platform="wechat",
            external_account_id=uid,
            handle=uid,
            display_name=pending["account_name"],
            home_url=None,
            avatar_url=avatar if safe else None,
            bio=reply.get("bio", "")[:1000],
            evidence_kind="wechat_profile_cache",
            profile_observed_at=stamp.isoformat(),
            reason_code="wechat_cache_stale" if age > 21600 else "background_check_required",
        )
        db.execute(
            """INSERT INTO data.follow_candidates(org_id,user_id,platform,external_account_id,profile)
               VALUES(%s,%s,'wechat',%s,%s) RETURNING id""",
            (*scope, uid, Json(profile)),
        )
        candidate = db.fetchone()["id"]
    elif code not in ("wechat_not_found", "wechat_ambiguous", "wechat_cache_unavailable"):
        raise ValueError("invalid_lookup_state")
    db.execute(
        """UPDATE data.wechat_profile_requests SET state=%s,candidate_id=%s,
        expires_at=now()+interval '2 minutes' WHERE id=%s""",
        (code, candidate, key),
    )


def main() -> None:
    """Private Compose command for the Windows reader. Invalid scopes or replies raise ValueError."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["claim", "finish"])
    args = parser.parse_args()
    org, member = os.environ["DP_WECHAT_LOOKUP_MEMBER"].split("/")
    scope = (str(UUID(org)), str(UUID(member)))
    payload = json.loads(sys.stdin.buffer.read(16384)) if args.action == "finish" else None
    with database() as db:
        if args.action == "claim":
            print(json.dumps(_claim(db, scope)))
        else:
            _finish(db, scope, payload)


if __name__ == "__main__":
    main()
