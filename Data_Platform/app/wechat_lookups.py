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

from scripts.wechat_locator import ARTICLE_KEY, NATIVE_ID, PROFILE_KEY

from .auth import Actor
from .db import database


def authorized(actor: Actor) -> bool:
    """Return whether this exact org/member pair is allowed to consult the host cache."""
    return f"{actor.org_id}/{actor.user_id}" == os.getenv("DP_WECHAT_LOOKUP_MEMBER")


def checked_profile(profile: dict) -> dict:
    """Recheck the six-hour limit when a candidate crosses the boundary before confirmation."""
    if profile.get("evidence_kind") != "wechat_profile_cache":
        return profile
    try:
        observed = datetime.fromisoformat(profile["profile_observed_at"])
        age = (datetime.now(UTC) - observed).total_seconds()
    except (TypeError, KeyError, ValueError):
        return dict(profile, reason_code="wechat_cache_unavailable", latest_published_at=None)
    if age < 0 or age > 21600:
        return dict(
            profile,
            reason_code="wechat_cache_unavailable" if age < 0 else "wechat_cache_stale",
            latest_published_at=None,
        )
    return profile


def request_profile(actor: Actor, name: str) -> tuple[dict | None, str]:
    """Queue an exact name, gh_ ID or lead digest. Only the host can attest identity."""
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


def park_stale_job(db, job: dict) -> dict:
    """Keep the same failed V2 lease dormant until a new profile arrives. DB errors propagate."""
    if job["attempts"] >= job["attempt_limit"] or not (
        member := os.getenv("DP_WECHAT_LOOKUP_MEMBER")
    ):
        return job
    db.execute(
        """UPDATE data.collector_jobs j SET status='queued',finished_at=NULL,
            ready_at=j.created_at+interval '24 hours'
           FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
           JOIN data.collector_platform_settings p ON p.org_id=s.org_id AND p.platform=a.platform
           WHERE j.id=%s AND j.source_id=s.id AND j.status='failed' AND NOT j.stop_requested
             AND j.created_at>now()-interval '24 hours' AND s.business_status='active'
             AND s.scope='personal' AND s.org_id::text||'/'||s.owner_id::text=%s
             AND a.platform='wechat' AND a.external_account_id IS NOT NULL
             AND p.enabled AND p.collector_type='weixinmp_v2' AND j.collector_type=p.collector_type
             AND EXISTS(SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id AND
               f.org_id=s.org_id AND f.user_id=s.owner_id)
             AND EXISTS(SELECT 1 FROM data.source_subscriptions sub WHERE sub.source_id=s.id
               AND sub.user_id=s.owner_id AND sub.is_following) RETURNING j.*""",
        (job["id"], member),
    )
    return db.fetchone() or job


def _waiting(db, scope):
    db.execute(
        """SELECT j.id,a.display_name AS account_name,a.external_account_id,
           floor(extract(epoch from j.created_at)*1000)::bigint AS after_ms
           FROM data.collector_jobs j JOIN data.sources s ON s.id=j.source_id
           JOIN data.source_accounts a ON a.id=s.account_id
           JOIN data.collector_platform_settings p ON p.org_id=s.org_id AND p.platform=a.platform
           JOIN data.source_subscriptions sub ON sub.source_id=s.id AND sub.user_id=s.owner_id
           WHERE j.status='queued' AND j.ready_at>clock_timestamp() AND NOT j.stop_requested
           AND a.platform='wechat' AND p.enabled AND p.collector_type='weixinmp_v2'
           AND j.collector_type=p.collector_type AND s.business_status='active'
           AND s.scope='personal' AND sub.is_following AND s.org_id=%s AND s.owner_id=%s
           AND j.created_at>clock_timestamp()-interval '24 hours'
           AND (EXISTS(SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id
             AND f.org_id=s.org_id AND f.user_id=s.owner_id
             AND f.response->>'initial_job_id'=j.id::text AND f.response->>'result'='waiting_for_refresh')
             OR EXISTS(SELECT 1 FROM data.collector_attempts t WHERE t.job_id=j.id AND t.attempt=j.attempts
               AND t.errors->0->>'reason'='weixinmp_profile_cache_stale'))
           ORDER BY j.created_at""",
        scope,
    )
    return db.fetchall()


def _wake(db, scope, payload):
    pending = {j["id"]: j for j in _waiting(db, scope)}
    for item in payload:
        job = pending.get(item["id"])
        if not job or item["uid"] != job["external_account_id"]:
            continue
        observed = int(item["observed"])
        if (
            observed * 1000 <= job["after_ms"]
            or not 0 <= (datetime.now(UTC).timestamp() - observed) <= 21600
        ):
            continue
        db.execute(
            """UPDATE data.collector_jobs SET ready_at=now() WHERE id=%s
             AND status='queued' AND NOT stop_requested AND ready_at>clock_timestamp()
             AND created_at>clock_timestamp()-interval '24 hours'""",
            (job["id"],),
        )
        if db.rowcount:
            db.execute(
                """DELETE FROM data.wechat_profile_requests
                       WHERE org_id=%s AND user_id=%s AND account_name IN (%s,%s) AND state='ok'""",
                (*scope, job["account_name"], job["external_account_id"]),
            )


def _identity_matches(query: str, uid: str, name: str, article_key: str | None = None) -> bool:
    if not isinstance(uid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", uid):
        return False
    if not isinstance(name, str) or not name.strip() or len(name) > 100 or not name.isprintable():
        return False
    if ARTICLE_KEY.fullmatch(query) or PROFILE_KEY.fullmatch(query):
        return query == article_key
    if NATIVE_ID.fullmatch(query):
        return uid == query
    return name == query


def _save_profile(db, scope, query, reply, *, issuer=None):
    uid = reply["uid"]
    if not _identity_matches(query, uid, reply["name"], reply.get("article_key")):
        raise ValueError("identity_mismatch")
    stamp = datetime.fromtimestamp(int(reply["observed"]), UTC)
    age = (datetime.now(UTC) - stamp).total_seconds()
    by_url = ARTICLE_KEY.fullmatch(query) or PROFILE_KEY.fullmatch(query)
    if age < 0 or (by_url and (age > 21600 or not reply.get("published"))):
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
        display_name=reply["name"],
        home_url=None,
        avatar_url=avatar if safe else None,
        bio=reply.get("bio", "")[:1000],
        evidence_kind="wechat_profile_cache",
        matched_by=("article" if ARTICLE_KEY.fullmatch(query) else "home")
        if by_url
        else "id"
        if NATIVE_ID.fullmatch(query)
        else "name",
        profile_observed_at=stamp.isoformat(),
        reason_code="wechat_cache_stale" if age > 21600 else "background_check_required",
    )
    if age <= 21600 and reply.get("published"):
        published = datetime.fromisoformat(reply["published"])
        if published.tzinfo is None or (published - stamp).total_seconds() > 5:
            raise ValueError("invalid_publication")
        profile["latest_published_at"] = published.isoformat()
    if issuer is not None:
        if age > 60 or not profile.get("latest_published_at"):
            raise ValueError("invalid_observation")
        profile.update(reader="wechat_desktop", matched_by="desktop", issuer=issuer)
    db.execute(
        """INSERT INTO data.follow_candidates(org_id,user_id,platform,external_account_id,profile)
           VALUES(%s,%s,'wechat',%s,%s) RETURNING id""",
        (*scope, uid, Json(profile)),
    )
    return db.fetchone()["id"]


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
        candidate = _save_profile(db, scope, pending["account_name"], reply)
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
    parser.add_argument("action", choices=["claim", "finish", "watch", "wake"])
    args = parser.parse_args()
    org, member = os.environ["DP_WECHAT_LOOKUP_MEMBER"].split("/")
    scope = (str(UUID(org)), str(UUID(member)))
    payload = (
        json.loads(sys.stdin.buffer.read(65536)) if args.action in ("finish", "wake") else None
    )
    with database() as db:
        if args.action == "watch":
            print(json.dumps({"query": _claim(db, scope), "pending": _waiting(db, scope)}))
        elif args.action == "wake":
            _wake(db, scope, payload)
        elif args.action == "claim":
            print(json.dumps(_claim(db, scope)))
        else:
            _finish(db, scope, payload)


if __name__ == "__main__":
    main()
