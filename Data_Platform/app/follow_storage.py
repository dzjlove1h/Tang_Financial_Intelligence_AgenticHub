"""Storage consent for confirmed local subscriptions."""

from fastapi import HTTPException
from psycopg2.extras import RealDictCursor

from .auth import Actor
from .storage import audit


def ensure_follow_storage(
    db: RealDictCursor, actor: Actor, sid: str, platform: str, days: int | None
) -> None:
    """Require explicit consent for missing policies. Raise HTTP 409 on missing or denied access."""
    kinds = {"body", "image", "video"}
    if platform != "x":
        kinds.add("raw")
    db.execute(
        "SELECT kind,storage_allowed FROM data.retention_policies WHERE source_id=%s AND kind=ANY(%s) FOR SHARE",
        (sid, sorted(kinds)),
    )
    for rule in db.fetchall():
        if not rule["storage_allowed"]:
            raise HTTPException(409, "policy_blocked")
        kinds.discard(rule["kind"])
    if kinds and not days:
        raise HTTPException(409, "storage_consent_required")
    for kind in sorted(kinds):
        basis = "Member requested local public content storage"
        db.execute(
            """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,export_allowed,
                   basis,changed_by,retention_days) VALUES(%s,%s,true,false,%s,%s,%s)""",
            (sid, kind, basis, actor.user_id, days),
        )
        audit(db, sid, None, actor.user_id, "policy_" + kind, basis)


def check_follow_storage(
    db: RealDictCursor, actor: Actor, sid: str, days: int | None = None
) -> None:
    """Enforce follow policy on subsequent manual and scheduled requests, or raise HTTP 409."""
    db.execute(
        """SELECT a.platform,a.external_account_id,s.access_status
        FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
        WHERE s.id=%s AND EXISTS(SELECT 1 FROM data.follow_operations f WHERE f.source_id=s.id)""",
        (sid,),
    )
    row = db.fetchone()
    if not row:
        return
    if not row["external_account_id"]:
        raise HTTPException(409, "author_identity_unverified")
    if row["access_status"] in ("restricted", "unavailable"):
        raise HTTPException(409, "source_inactive")
    ensure_follow_storage(db, actor, sid, row["platform"], days)
