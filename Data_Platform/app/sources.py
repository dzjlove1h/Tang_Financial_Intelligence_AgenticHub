from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from .auth import Actor, CurrentActor
from .db import database

router = APIRouter(prefix="/v1", tags=["sources"])
Scope = Literal["personal", "organization"]


class SourceInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    platform: Literal["xiaohongshu", "wechat", "x", "douyin"]
    display_name: str = Field(min_length=1, max_length=250)
    handle: str | None = Field(default=None, min_length=1, max_length=250)
    home_url: HttpUrl | None = None
    scope: Scope
    import_key: UUID | None = None


def visible_source(cursor, actor: Actor, source_id: UUID, *, write: bool = False) -> dict:
    cursor.execute(
        """SELECT * FROM data.sources WHERE org_id=%s AND id=%s
            AND (scope='organization' OR owner_id=%s) FOR UPDATE""",
        (actor.org_id, str(source_id), actor.user_id),
    )
    row = cursor.fetchone()
    if not row:
        raise HTTPException(404, "Source not found")
    if write and row["scope"] == "organization" and actor.role != "admin":
        raise HTTPException(403, "Administrator required")
    return row


def record(cursor, actor: Actor, source_id: str, action: str) -> None:
    cursor.execute(
        "INSERT INTO data.source_actions(source_id,actor_id,action) VALUES (%s,%s,%s)",
        (source_id, actor.user_id, action),
    )


def ensure_source(cursor, actor: Actor, account_id: str, scope: Scope, platform: str) -> str:
    owner = actor.user_id if scope == "personal" else None
    cursor.execute(
        """INSERT INTO data.sources(org_id,account_id,scope,owner_id,created_by)
           VALUES (%s,%s,%s,%s,%s) ON CONFLICT (org_id,account_id,scope,owner_id)
           DO UPDATE SET account_id=excluded.account_id RETURNING id""",
        (actor.org_id, account_id, scope, owner, actor.user_id),
    )
    source_id = cursor.fetchone()["id"]
    cursor.execute(
        """INSERT INTO data.collection_configs(source_id,provider_id) VALUES (%s,%s)
           ON CONFLICT(source_id) DO NOTHING""",
        (source_id, f"manual-{platform}"),
    )
    return source_id


def candidate_key(actor: Actor, item: SourceInput) -> str:
    """Normalize exact X aliases before both individual and file-based creation."""
    if item.platform == "x" and (item.handle or item.home_url):
        from .follow_adapters import Unavailable, x_locator

        try:
            value, post = x_locator(item.handle or str(item.home_url))
            if not post:
                return "handle:" + value
        except Unavailable:
            pass
    if item.handle:
        key = "handle:" + (item.handle.casefold() if item.platform == "x" else item.handle)
    elif item.home_url:
        key = "url:" + str(item.home_url)
    else:
        key = f"candidate:{actor.org_id}:{actor.user_id}:{item.import_key or uuid4()}"
    return key


def add_source(cursor, actor: Actor, item: SourceInput) -> str:
    if item.scope == "organization" and actor.role != "admin":
        raise HTTPException(403, "Administrator required")
    key = candidate_key(actor, item)
    cursor.execute(
        """INSERT INTO data.source_accounts(platform,candidate_key,display_name,handle,home_url)
           VALUES (%s,%s,%s,%s,%s) ON CONFLICT(platform,candidate_key)
           DO UPDATE SET candidate_key=excluded.candidate_key RETURNING id""",
        (
            item.platform,
            key,
            item.display_name,
            key[7:] if item.platform == "x" and key.startswith("handle:") else item.handle,
            str(item.home_url) if item.home_url else None,
        ),
    )
    source_id = ensure_source(cursor, actor, cursor.fetchone()["id"], item.scope, item.platform)
    cursor.execute(
        "INSERT INTO data.source_subscriptions(org_id,user_id,source_id) VALUES (%s,%s,%s) "
        "ON CONFLICT (user_id,source_id) DO UPDATE SET is_following=true",
        (actor.org_id, actor.user_id, source_id),
    )
    cursor.execute(
        "UPDATE data.sources SET display_label=coalesce(display_label,%s) WHERE id=%s",
        (item.display_name, source_id),
    )
    record(cursor, actor, source_id, "add")
    return source_id


@router.post("/sources")
def create_source(item: SourceInput, actor: CurrentActor) -> dict:
    with database() as cursor:
        return {"id": add_source(cursor, actor, item)}


@router.get("/sources")
def list_sources(actor: CurrentActor, include_latest: bool = False) -> list[dict]:
    """List visible sources, optionally including their latest active content metadata."""
    latest = ""
    if include_latest:
        latest = """(SELECT jsonb_build_object('id',c.id,'title',c.title,'source_url',c.source_url)
                 FROM data.source_contents sc JOIN data.contents c ON c.id=sc.content_id
                 WHERE sc.source_id=s.id AND c.status='active'
                 ORDER BY coalesce(c.published_at,c.collected_at) DESC,c.id DESC LIMIT 1)
                 AS latest_content,"""
    with database() as cursor:
        cursor.execute(
            f"""SELECT {latest} s.*,a.platform,a.handle,coalesce(s.display_label,a.display_name) AS display_name,a.home_url,c.provider_id,c.enabled,
                      ss.last_success_at,lr.status AS last_run_status,lr.id AS last_run_id,
                      (SELECT count(*) FROM data.source_contents sc WHERE sc.source_id=s.id) AS content_count,
                      EXISTS(SELECT 1 FROM data.source_subscriptions sub WHERE sub.source_id=s.id
                             AND sub.user_id=%s AND sub.is_following) AS subscribed
                 FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
                 JOIN data.collection_configs c ON c.source_id=s.id
                 LEFT JOIN data.source_sync_states ss ON ss.config_id=c.id
                 LEFT JOIN LATERAL (SELECT r.id,r.status FROM data.collection_runs r WHERE r.config_id=c.id
                                    ORDER BY r.started_at DESC LIMIT 1) lr ON true
                WHERE s.org_id=%s AND (s.scope='organization' OR s.owner_id=%s)
                ORDER BY s.created_at,s.id""",
            (actor.user_id, actor.org_id, actor.user_id),
        )
        return cursor.fetchall()


def stop_outstanding(cursor, sid: str) -> None:
    """Stop a member’s batch on unfollow and shared jobs on the last unfollow, even if leased."""
    cursor.execute(
        """UPDATE data.collector_jobs j SET stop_requested=true,
        status=CASE WHEN j.status='running' THEN j.status ELSE 'failed' END,
        finished_at=CASE WHEN j.status='running' THEN NULL ELSE now() END
        WHERE j.source_id=%s AND j.status IN ('queued','retrying','running')
        AND NOT EXISTS (SELECT 1 FROM data.sources s JOIN data.source_subscriptions sub
        ON sub.source_id=s.id
        LEFT JOIN data.collector_batch_items i ON i.job_id=j.id
        LEFT JOIN data.collector_batches b ON b.id=i.batch_id
        WHERE s.id=j.source_id AND s.business_status='active' AND sub.is_following
          AND (i.batch_id IS NULL OR (sub.org_id=b.org_id AND sub.user_id=b.user_id)))""",
        (sid,),
    )


@router.post("/sources/{source_id}/actions/{action}")
def act(
    source_id: UUID,
    action: Literal["subscribe", "unsubscribe", "pause", "resume", "archive", "request-delete"],
    actor: CurrentActor,
) -> dict:
    with database() as cursor:
        write = action not in ("subscribe", "unsubscribe")
        source = visible_source(cursor, actor, source_id, write=write)
        sid = str(source_id)
        if action == "subscribe":
            cursor.execute(
                "INSERT INTO data.source_subscriptions(org_id,user_id,source_id) VALUES (%s,%s,%s) "
                "ON CONFLICT (user_id,source_id) DO UPDATE SET is_following=true",
                (actor.org_id, actor.user_id, sid),
            )
        elif action == "unsubscribe":
            cursor.execute(
                "UPDATE data.source_subscriptions SET is_following=false WHERE source_id=%s AND user_id=%s",
                (sid, actor.user_id),
            )
        elif action != "request-delete":
            state = {"pause": "paused", "resume": "active", "archive": "archived"}[action]
            if source["business_status"] == "archived" and state != "archived":
                raise HTTPException(409, "Archived source requires review")
            cursor.execute("UPDATE data.sources SET business_status=%s WHERE id=%s", (state, sid))
            cursor.execute(
                "UPDATE data.collection_configs SET enabled=%s WHERE source_id=%s",
                (state == "active" and source["access_status"] == "validated", sid),
            )
        if action in ("unsubscribe", "pause", "archive"):
            stop_outstanding(cursor, sid)
        record(cursor, actor, sid, action)
        return {"status": "review_requested" if action == "request-delete" else "ok"}


@router.post("/sources/{source_id}/promotions")
def request_promotion(source_id: UUID, actor: CurrentActor) -> dict:
    with database() as cursor:
        row = visible_source(cursor, actor, source_id)
        if row["scope"] != "personal":
            raise HTTPException(409, "Source is already public")
        cursor.execute(
            """INSERT INTO data.source_promotion_requests(source_id,requested_by) VALUES (%s,%s)
               ON CONFLICT (source_id) WHERE decision='pending' DO UPDATE SET source_id=excluded.source_id
               RETURNING id""",
            (str(source_id), actor.user_id),
        )
        return dict(cursor.fetchone())


@router.post("/promotions/{request_id}/{decision}")
def review(
    request_id: UUID, decision: Literal["approved", "rejected"], actor: CurrentActor
) -> dict:
    if actor.role != "admin":
        raise HTTPException(403, "Administrator required")
    with database() as cursor:
        cursor.execute(
            """SELECT r.*,s.account_id,a.platform FROM data.source_promotion_requests r
               JOIN data.sources s ON s.id=r.source_id JOIN data.source_accounts a ON a.id=s.account_id
               WHERE r.id=%s AND s.org_id=%s FOR UPDATE OF r""",
            (str(request_id), actor.org_id),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(404, "Request not found")
        if row["decision"] != "pending":
            if row["decision"] != decision:
                raise HTTPException(409, "Request already reviewed")
            return {"decision": decision, "public_source_id": row["public_source_id"]}
        public = None
        if decision == "approved":
            public = ensure_source(
                cursor, actor, row["account_id"], "organization", row["platform"]
            )
        cursor.execute(
            """UPDATE data.source_promotion_requests SET reviewed_by=%s,reviewed_at=now(),decision=%s,
               public_source_id=%s WHERE id=%s""",
            (actor.user_id, decision, public, str(request_id)),
        )
        record(cursor, actor, row["source_id"], "promotion_" + decision)
        return {"decision": decision, "public_source_id": public}
