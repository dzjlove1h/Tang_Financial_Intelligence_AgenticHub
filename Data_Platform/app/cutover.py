"""Offline migration. Use the privileged migration container, never the public API."""

import argparse
import hashlib
import json
import re
import sys
from uuid import UUID

from .accounts import Create, bind_credentials
from .db import database
from .login import password_hash
from .session_store import audit, revoke


def bootstrap(org: str, user: str, code: str, login: str, nickname: str, password: str) -> None:
    """Bind a legacy membership once, preserving its UUID. Invalid input aborts the transaction."""
    body = Create(login=login, nickname=nickname)
    if not re.fullmatch("[a-z0-9][a-z0-9-]{1,39}", code):
        raise ValueError("Invalid organization code")
    encoded = password_hash(password)
    with database() as db:
        db.execute("SELECT org_code FROM identity.organizations WHERE id=%s FOR UPDATE", (org,))
        organization = db.fetchone()
        db.execute(
            """SELECT org_id,user_id,role FROM identity.memberships
                      WHERE org_id=%s AND user_id=%s AND status='legacy' FOR UPDATE""",
            (org, user),
        )
        actor = db.fetchone()
        if not organization or not actor or organization["org_code"] not in (None, code):
            raise ValueError("Expected matching legacy membership")
        if organization["org_code"] is None:
            if actor["role"] != "admin":
                raise ValueError("Bind the administrator first")
            db.execute("UPDATE identity.organizations SET org_code=%s WHERE id=%s", (code, org))
        bind_credentials(db, org, user, body.login, body.nickname)
        db.execute(
            """UPDATE identity.member_credentials SET password_hash=%s,password_changed_at=now()
                      WHERE org_id=%s AND user_id=%s""",
            (encoded, org, user),
        )
        db.execute(
            "UPDATE identity.memberships SET status='active' WHERE org_id=%s AND user_id=%s",
            (org, user),
        )
        revoke(db, actor, "legacy_bound")
        audit(db, "legacy_bound", actor, user, kind="operator")


def transfer(
    org: str,
    user: str,
    batch: str,
    sources: int,
    articles: int,
    mode: str,
    basis: str,
    fingerprint: str | None = None,
) -> dict:
    """Check, apply or reverse an approved set. Drift, active work or conflicts abort atomically."""
    if mode not in ("check", "apply", "revert") or sources < 1 or articles < 0 or not basis.strip():
        raise ValueError("Invalid migration bounds")
    undo = mode == "revert"
    with database() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,12))", (org,))
        db.execute(
            """SELECT org_id,user_id FROM identity.memberships
                   WHERE org_id=%s AND user_id=%s AND role='admin' AND status IN ('legacy','active') FOR UPDATE""",
            (org, user),
        )
        actor = db.fetchone()
        if not actor:
            raise ValueError("Administrator must be the approved owner")
        db.execute(
            """SELECT source_id,original_owner,org_id,content_ids::text[] AS content_ids,reverted_at FROM identity.ownership_changes
                      WHERE batch_id=%s FOR UPDATE""",
            (batch,),
        )
        previous = db.fetchall()
        if previous:
            if any(r["original_owner"] != user or r["org_id"] != org for r in previous):
                raise ValueError("Batch belongs to another member")
            if (
                len(previous) != sources
                or len({c for r in previous for c in r["content_ids"]}) != articles
            ):
                raise ValueError("Batch inventory mismatch")
            if not undo or all(r["reverted_at"] for r in previous):
                return {
                    "batch": batch,
                    "result": "already_reverted"
                    if previous[0]["reverted_at"]
                    else "already_applied",
                }
        elif undo:
            raise ValueError("Unknown batch")
        db.execute("""LOCK TABLE data.sources,data.source_contents,data.source_subscriptions,
                   data.collector_jobs,data.source_promotion_requests,data.reference_grants
                   IN SHARE ROW EXCLUSIVE MODE""")
        if undo:
            db.execute(
                """SELECT id FROM data.sources WHERE id=ANY(%s::uuid[]) AND scope='organization'
                        AND org_id=%s AND created_by=%s""",
                ([r["source_id"] for r in previous], org, user),
            )
        else:
            db.execute(
                """SELECT s.id FROM data.sources s JOIN data.source_subscriptions sub ON s.id=sub.source_id
                        WHERE s.org_id=%s AND s.owner_id=%s AND s.created_by=%s AND s.scope='personal'
                        AND sub.user_id=%s AND sub.is_following AND s.business_status='active'""",
                (org, user, user, user),
            )
        ids = [r["id"] for r in db.fetchall()]
        db.execute(
            """SELECT s.id,coalesce(array_agg(sc.content_id::text ORDER BY sc.content_id)
                      FILTER(WHERE sc.content_id IS NOT NULL),'{}'::text[]) AS contents
                      FROM data.sources s LEFT JOIN data.source_contents sc ON s.id=sc.source_id
                      WHERE s.id=ANY(%s::uuid[]) GROUP BY s.id""",
            (ids,),
        )
        items = {r["id"]: r["contents"] for r in db.fetchall()}
        db.execute(
            """SELECT id FROM data.contents WHERE id=ANY(%s::uuid[]) ORDER BY id FOR SHARE""",
            ([c for group in items.values() for c in group],),
        )
        db.execute(
            """SELECT s.id,s.account_id,s.business_status,sc.content_id,c.version
                      FROM data.sources s LEFT JOIN data.source_contents sc ON s.id=sc.source_id
                      LEFT JOIN data.contents c ON sc.content_id=c.id WHERE s.id=ANY(%s::uuid[])
                      ORDER BY s.id,sc.content_id FOR SHARE OF s""",
            (ids,),
        )
        manifest = hashlib.sha256(json.dumps(db.fetchall(), sort_keys=True).encode()).hexdigest()
        if fingerprint and fingerprint != manifest:
            raise ValueError("Approved source, content or version changed")
        if undo:
            db.execute(
                """SELECT 1 FROM data.reference_grants g JOIN identity.ownership_changes o
                          ON o.source_id=g.source_id WHERE o.batch_id=%s AND g.created_at>=o.executed_at
                          AND g.revoked_at IS NULL LIMIT 1""",
                (batch,),
            )
            if db.fetchone():
                raise ValueError("Review and revoke later reference grants first")
        count = len({c for group in items.values() for c in group})
        if (
            len(ids) != sources
            or count != articles
            or (undo and items != {r["source_id"]: r["content_ids"] for r in previous})
        ):
            raise ValueError(f"Inventory mismatch: {len(ids)} sources, {count} articles")
        db.execute(
            """SELECT EXISTS(SELECT FROM data.collector_jobs WHERE source_id=ANY(%s::uuid[])
                        AND status IN ('running','retrying','queued'))
                     OR EXISTS(SELECT FROM data.source_promotion_requests WHERE source_id=ANY(%s::uuid[]) AND decision='pending')
                     OR EXISTS(SELECT FROM data.source_subscriptions WHERE source_id=ANY(%s::uuid[]) AND user_id<>%s)
                     OR EXISTS(SELECT FROM data.sources s JOIN data.sources x ON s.account_id=x.account_id AND x.org_id=s.org_id
                        WHERE s.id=ANY(%s::uuid[]) AND x.id<>s.id AND x.owner_id IS NOT DISTINCT FROM %s::uuid)
                     AS conflict""",
            (ids, ids, ids, user, ids, user if undo else None),
        )
        if db.fetchone()["conflict"]:
            raise ValueError("Active collection, promotion, other subscriber or scope conflict")
        if mode == "apply":
            db.executemany(
                """INSERT INTO identity.ownership_changes(batch_id,org_id,source_id,original_owner,
                            approved_by,basis_ref,content_ids) VALUES(%s,%s,%s,%s,%s,%s,%s::uuid[])""",
                [(batch, org, sid, user, user, basis, cids) for sid, cids in items.items()],
            )
        if undo:
            db.execute(
                "UPDATE identity.ownership_changes SET reverted_at=now() WHERE batch_id=%s",
                (batch,),
            )
        if mode != "check":
            db.execute(
                "UPDATE data.sources SET scope=%s,owner_id=%s WHERE id=ANY(%s::uuid[])",
                ("personal" if undo else "organization", user if undo else None, ids),
            )
            action = "ownership_" + mode
            db.execute(
                "INSERT INTO data.source_actions(source_id,actor_id,action) SELECT unnest(%s::uuid[]),%s,%s",
                (ids, user, action),
            )
            audit(db, action, actor, batch, kind="operator")
        return {
            "batch": batch,
            "result": mode,
            "sources": len(ids),
            "articles": count,
            "fingerprint": manifest,
        }


def main() -> None:
    """Read the password on standard input. Exit nonzero without logging credential material."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True, type=UUID)
    parser.add_argument("--user", required=True, type=UUID)
    commands = parser.add_subparsers(dest="mode", required=True)
    bind = commands.add_parser("bind")
    for item in ("code", "login", "nickname"):
        bind.add_argument("--" + item, required=True)
    for mode in ("check", "apply", "revert"):
        change = commands.add_parser(mode)
        change.add_argument("--batch", required=True, type=UUID)
        change.add_argument("--sources", required=True, type=int)
        change.add_argument("--articles", required=True, type=int)
        change.add_argument("--basis", required=True)
        change.add_argument("--fingerprint", required=mode != "check")
    args = parser.parse_args()
    org, user = str(args.org), str(args.user)
    if args.mode == "bind":
        try:
            bootstrap(
                org, user, args.code, args.login, args.nickname, sys.stdin.readline().rstrip("\r\n")
            )
        except Exception as error:
            raise SystemExit("Binding rejected: " + type(error).__name__) from None
        print("Bound membership")
    else:
        print(
            json.dumps(
                transfer(
                    org,
                    user,
                    str(args.batch),
                    args.sources,
                    args.articles,
                    args.mode,
                    args.basis,
                    args.fingerprint,
                )
            )
        )


if __name__ == "__main__":
    main()
