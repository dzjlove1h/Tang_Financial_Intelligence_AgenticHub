"""Member-bound discovery, confirmation, personal subscriptions and their first collection."""

from hashlib import sha256
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, HTTPException, Query, Response
from psycopg2.errors import UniqueViolation
from psycopg2.extras import Json, RealDictCursor
from pydantic import BaseModel, ConfigDict, Field, model_validator

from scripts.wechat_locator import ARTICLE_KEY, PROFILE_KEY, lead_key, native_profile, profile_key

from . import browser_lookups, wechat_desktop, wechat_lookups
from .auth import Actor, CurrentActor
from .collector_queue import Platform
from .collectors import CollectionSchedule, Trigger, enqueue, save_schedule
from .db import database
from .follow_adapters import LINK, Unavailable, browser_locator, lookup, matches_identity
from .follow_storage import ensure_follow_storage
from .sources import Scope, ensure_source, record, stop_outstanding, visible_source

router = APIRouter(prefix="/v2", tags=["local follows"])
VISIBLE = """s.org_id=%s AND (s.scope='organization' OR s.owner_id=%s)"""
FOLLOWING = """EXISTS (SELECT 1 FROM data.source_subscriptions sub
             WHERE sub.user_id=%s AND sub.source_id=s.id AND sub.is_following)"""
PROFILE = """s.id AS source_id,s.scope,a.platform,a.external_account_id,
           coalesce(s.display_label,a.display_name) AS display_name,
           a.handle,a.home_url,s.business_status,s.access_status"""


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Resolve(Input):
    platform: Platform
    input: str = Field(min_length=1, max_length=2048)
    candidate_id: UUID | None = None
    wechat_choice_id: UUID | None = None
    poll_only: bool = False


class Search(Input):
    platform: Platform
    query: str = Field(min_length=1, max_length=2048)
    mode: Literal["local", "external", "all"] = "all"
    match: Literal["auto", "nickname", "cached_article", "wechat_client"] = "auto"
    operation_id: UUID | None = None
    poll_only: bool = False
    limit: int = Field(ge=1, le=50, default=20)
    cursor: UUID | None = None


class Operation(Input):
    operation_id: UUID


class Work(Operation):
    input: str = Field(min_length=1, max_length=2048)
    storage_days: int | None = Field(default=None, ge=1, le=36500)


class Subscribe(Operation):
    initial_fetch: Literal["latest_one", "none"] = "none"
    storage_days: int | None = Field(default=None, ge=1, le=36500)

    @model_validator(mode="after")
    def check_storage(self):
        if self.storage_days is not None and self.initial_fetch == "none":
            raise ValueError("Storage is only requested during explicit collection")
        return self


class Confirm(Subscribe):
    candidate_id: UUID
    scope: Scope = "personal"
    initial_fetch: Literal["latest_one", "none", "when_fresh", "specified"] = "latest_one"
    interval_seconds: int | None = Field(default=None, ge=60, le=604800)


def _settings(db, actor, platform):
    db.execute(
        """SELECT enabled,collector_type FROM data.collector_platform_settings
               WHERE org_id=%s AND platform=%s""",
        (actor.org_id, platform),
    )
    return db.fetchone() or {"enabled": False, "collector_type": None}


@router.get("/account-capabilities")
def capabilities(platform: Platform, actor: CurrentActor) -> dict:
    """Return the actual platform policy without exposing credentials."""
    xhs = platform == "xiaohongshu" and browser_lookups.authorized(actor)
    desktop = platform == "wechat" and wechat_desktop.enabled(actor)
    x_people = platform == "x" and browser_lookups.session_enabled(
        platform, f"{actor.org_id}/{actor.user_id}"
    )
    with database() as db:
        return {
            "platform": platform,
            **_settings(db, actor, platform),
            "supports_schedule": platform != "douyin",
            "local_session_configured": xhs
            or browser_lookups.session_enabled(platform, f"{actor.org_id}/{actor.user_id}"),
            "wechat_desktop": desktop,
            "external_keyword_search": xhs or x_people or desktop,
            "external_input": "keyword_handle_id_or_link"
            if xhs
            else "keyword_handle_or_link"
            if x_people
            else "handle_or_link"
            if platform == "x"
            else "client_keyword_or_cached_profile_or_article"
            if desktop
            else "exact_cached_name_id_or_article"
            if platform == "wechat" and wechat_lookups.authorized(actor)
            else "official_link",
            "worker_status": "unknown",
        }


def _decorate(db, actor, row):
    p = wechat_lookups.checked_profile(row["profile"])
    db.execute(
        f"""SELECT s.id,s.scope,s.business_status,s.access_status,{FOLLOWING} AS subscribed
                FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
                WHERE {VISIBLE} AND a.platform=%s AND a.external_account_id=%s
                ORDER BY (s.scope='personal') DESC,s.id""",
        (actor.user_id, actor.org_id, actor.user_id, p["platform"], p["external_account_id"]),
    )
    matches = db.fetchall()
    existing = next((m for m in matches if m["scope"] == "personal"), None)
    config = _settings(db, actor, p["platform"])
    reason = p.get("reason_code")
    if not config["enabled"]:
        reason = "platform_disabled"
    elif p["platform"] == "wechat" and config["collector_type"] != "weixinmp_v2":
        reason = "background_only"
    if existing and existing["business_status"] != "active":
        reason = existing["business_status"]
    if existing and existing["access_status"] in ("restricted", "unavailable"):
        reason = "source_inactive"
    can_request = reason in (None, "background_check_required", "manual_only")
    return {
        **p,
        "candidate_id": row["id"],
        "observed_at": p.get("profile_observed_at", row["checked_at"]),
        "expires_at": row["expires_at"],
        "source_id": existing["id"] if existing else None,
        "scope": "personal",
        "subscribed": bool(existing and existing["subscribed"]),
        "visible_sources": matches,
        "identity_status": "profile_required"
        if p["evidence_kind"] == "user_search"
        else "verified",
        "reason_code": reason,
        "can_request": can_request,
        "can_wait_for_refresh": reason == "wechat_cache_stale"
        and p["evidence_kind"] == "wechat_profile_cache",
        "collectability": "ready"
        if not reason
        else "check_on_request"
        if can_request
        else "blocked",
    }


def _get(db, actor, candidate_id):
    db.execute(
        """SELECT *,expires_at<=clock_timestamp() AS expired FROM data.follow_candidates
               WHERE id=%s AND org_id=%s AND user_id=%s""",
        (str(candidate_id), actor.org_id, actor.user_id),
    )
    row = db.fetchone()
    if (
        not row
        or (
            row["profile"].get("evidence_kind") == "wechat_profile_cache"
            and not wechat_lookups.authorized(actor)
        )
        or (row["profile"].get("reader") == "wechat_desktop" and not wechat_desktop.enabled(actor))
        or (
            row["profile"].get("reader") == "local_browser"
            and not browser_lookups.authorized(actor)
        )
        or (
            row["profile"].get("session_bound")
            and not browser_lookups.session_enabled(
                row["platform"], f"{actor.org_id}/{actor.user_id}"
            )
        )
    ):
        raise HTTPException(404, "candidate_not_found")
    if row["expired"]:
        raise HTTPException(410, "candidate_expired")
    if not matches_identity(row["platform"], row["external_account_id"], row["profile"]):
        raise HTTPException(409, "identity_conflict")
    return row


def _external(actor, platform, value, *, nickname=False, expected=None, cached_article=False):
    if cached_article and platform != "wechat":
        return [], "invalid_search_term"
    if platform == "wechat":
        urls = LINK.findall(value)
        url = urls[0].rstrip(".,)") if len(urls) == 1 else ""
        key = lead_key(url)
        native = native_profile(value)
        home = profile_key(url)
        if (
            (cached_article and not key)
            or ARTICLE_KEY.fullmatch(value)
            or PROFILE_KEY.fullmatch(value)
            or ("weixin://" in value.lower() and (not native or urls))
        ):
            return [], "invalid_platform_url"
        if home or not urls or cached_article or (key and wechat_lookups.authorized(actor)):
            cached, state = wechat_lookups.request_profile(
                actor, native[0] if native else home or key or value
            )
            if cached:
                if (
                    native
                    and (cached["external_account_id"], cached["profile"]["display_name"]) != native
                ):
                    return [], "author_mismatch"
                with database() as db:
                    profile = _decorate(db, actor, cached)
                    if native:
                        profile["matched_by"] = "home"
                    return [profile], "ok"
            if not key or cached_article or state != "wechat_not_found":
                return [], state
    try:
        if nickname and (
            platform != "x"
            or not browser_lookups.session_enabled("x", f"{actor.org_id}/{actor.user_id}")
        ):
            return [], "browser_reader_not_configured"
        if browser_lookups.authorized(actor) and (
            url := browser_locator(platform, value, nickname=nickname)
        ):
            rows, state = browser_lookups.request_profiles(actor, platform, url)
            if not rows:
                return [], state
            with database() as db:
                return [_decorate(db, actor, row) for row in rows], "ok"
        profile = lookup(platform, value)
        if expected is not None:
            if (
                profile["external_account_id"] != expected["external_account_id"]
                or profile["handle"].casefold() != expected["handle"].casefold()
            ):
                return [], "author_mismatch"
            profile.update(reader="local_browser", session_bound=True)
    except Unavailable as error:
        return [], str(error)
    with database() as db:
        db.execute("DELETE FROM data.follow_candidates WHERE expires_at<=now()")
        db.execute(
            """INSERT INTO data.follow_candidates(org_id,user_id,platform,external_account_id,profile)
                    VALUES(%s,%s,%s,%s,%s) RETURNING *""",
            (actor.org_id, actor.user_id, platform, profile["external_account_id"], Json(profile)),
        )
        return [_decorate(db, actor, db.fetchone())], "ok"


@router.post("/accounts/resolve")
def resolve(item: Resolve, actor: CurrentActor) -> dict:
    """Resolve a public locator. Return a diagnostic instead of a fabricated account."""
    if item.wechat_choice_id or item.poll_only:
        if item.platform != "wechat" or item.candidate_id or not item.wechat_choice_id:
            raise HTTPException(422, "invalid_search_term")
        items, state = wechat_desktop.request_action(
            actor, item.wechat_choice_id, item.input, select=True, poll_only=item.poll_only
        )
        if items:
            with database() as db:
                items = [_decorate(db, actor, _get(db, actor, items[0]["candidate_id"]))]
        return {"items": items, "external_status": state, "next_cursor": None}
    expected = None
    if item.candidate_id:
        with database() as db:
            expected = _get(db, actor, item.candidate_id)["profile"]
        if (
            item.platform != "x"
            or expected["platform"] != "x"
            or expected.get("evidence_kind") != "user_search"
            or item.input != expected["home_url"]
        ):
            raise HTTPException(409, "identity_conflict")
    items, state = _external(actor, item.platform, item.input, expected=expected)
    return {"items": items, "external_status": state, "next_cursor": None}


@router.post("/accounts/search")
def search(item: Search, actor: CurrentActor) -> dict:
    """Find visible subscriptions and independently query supported external locators."""
    if item.match == "wechat_client" or item.operation_id or item.poll_only:
        if (
            item.platform != "wechat"
            or item.mode != "external"
            or item.cursor
            or item.match != "wechat_client"
            or not item.operation_id
        ):
            raise HTTPException(422, "invalid_search_term")
        items, state = wechat_desktop.request_action(
            actor, item.operation_id, item.query, select=False, poll_only=item.poll_only
        )
        return {"items": items[: item.limit], "external_status": state, "next_cursor": None}
    items, state = [], "not_requested"
    if not item.cursor and item.mode != "local":
        items, state = _external(
            actor,
            item.platform,
            item.query,
            nickname=item.match == "nickname",
            cached_article=item.match == "cached_article",
        )
        items = items[: item.limit]
    local = []
    if item.mode != "external":
        with database() as db:
            db.execute(
                f"""SELECT {PROFILE},{FOLLOWING} AS subscribed,'local' AS evidence_kind
                FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
                WHERE {VISIBLE} AND a.platform=%s AND (%s::uuid IS NULL OR s.id>%s)
                AND strpos(lower(concat_ws(' ',a.handle,a.display_name,s.display_label,
                    a.home_url,a.external_account_id)), lower(%s))>0
                ORDER BY s.id LIMIT %s""",
                (
                    actor.user_id,
                    actor.org_id,
                    actor.user_id,
                    item.platform,
                    str(item.cursor) if item.cursor else None,
                    str(item.cursor) if item.cursor else None,
                    item.query.removeprefix("@") or item.query,
                    item.limit + 1,
                ),
            )
            local = db.fetchall()
    seen = {
        s["id"] for entry in items for s in entry["visible_sources"] if s["scope"] == "personal"
    }
    items.extend(s for s in local[: item.limit] if s["source_id"] not in seen)
    return {
        "items": items,
        "external_status": state,
        "next_cursor": local[item.limit - 1]["source_id"] if len(local) > item.limit else None,
    }


@router.get("/account-candidates/{candidate_id}")
@router.post("/account-candidates/{candidate_id}/validate")
def candidate(candidate_id: UUID, actor: CurrentActor) -> dict:
    """Recheck ownership, evidence expiry and live platform settings. Raise 404 or 410."""
    with database() as db:
        return _decorate(db, actor, _get(db, actor, candidate_id))


def _account(db: RealDictCursor, actor: Actor, p: dict) -> str:
    platform, uid = p["platform"], p["external_account_id"]
    key = "handle:" + p["handle"].casefold() if platform == "x" else "native:" + uid
    keys = [key]
    if p.get("home_url"):
        keys.extend(["url:" + p["home_url"], "url:" + p["home_url"] + "/"])
    if platform == "x":
        keys.append("handle:@" + p["handle"].casefold())
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"follow/{platform}/{uid}",)
    )
    db.execute(
        """SELECT * FROM data.source_accounts WHERE platform=%s AND
                (external_account_id=%s OR candidate_key=ANY(%s)) ORDER BY id FOR UPDATE""",
        (platform, uid, keys),
    )
    rows = db.fetchall()
    if not rows:
        db.execute(
            """INSERT INTO data.source_accounts(platform,candidate_key,external_account_id,
            display_name,handle,home_url) VALUES(%s,%s,%s,%s,%s,%s) RETURNING id""",
            (platform, key, uid, p["display_name"], p["handle"], p["home_url"]),
        )
        return db.fetchone()["id"]
    account = rows[0]
    if len(rows) != 1 or account["external_account_id"] not in (None, uid):
        raise HTTPException(409, "identity_conflict")
    if account["external_account_id"] is None:
        # Legacy aliases have no authoritative identity. Never relabel someone else's archive.
        db.execute(
            """SELECT 1 FROM data.sources s WHERE s.account_id=%s AND (
                     s.org_id<>%s OR s.owner_id IS DISTINCT FROM %s OR
                     EXISTS(SELECT 1 FROM data.source_contents sc WHERE sc.source_id=s.id)) LIMIT 1""",
            (account["id"], actor.org_id, actor.user_id),
        )
        if db.fetchone():
            raise HTTPException(409, "legacy_identity_review")
    db.execute(
        """UPDATE data.source_accounts SET candidate_key=%s,external_account_id=%s,
               display_name=%s,handle=%s,home_url=%s WHERE id=%s""",
        (key, uid, p["display_name"], p["handle"], p["home_url"], account["id"]),
    )
    return account["id"]


def _apply(db, actor, item, action, source_id):
    create = isinstance(item, Confirm)
    if create:
        if item.scope == "organization" and actor.role != "admin":
            raise HTTPException(403, "administrator_required")
        p = wechat_lookups.checked_profile(_get(db, actor, item.candidate_id)["profile"])
        if p["evidence_kind"] == "user_search":
            raise HTTPException(409, "profile_check_required")
        platform = p["platform"]
        if (
            p.get("reader") == "wechat_desktop"
            or (
                (platform == "xiaohongshu" or p.get("session_bound"))
                and p.get("reader") == "local_browser"
            )
        ) and item.scope != "personal":
            raise HTTPException(422, "personal_session_required")
        if item.initial_fetch == "specified" and (platform != "douyin" or not p.get("work_url")):
            raise HTTPException(422, "douyin_work_required")
        if item.initial_fetch == "when_fresh" and (
            platform != "wechat"
            or p["evidence_kind"] != "wechat_profile_cache"
            or item.scope != "personal"
            or p.get("reason_code") not in ("wechat_cache_stale", "background_check_required")
        ):
            raise HTTPException(422, "wechat_profile_required")
        if item.interval_seconds and (platform == "douyin" or item.initial_fetch == "none"):
            raise HTTPException(422, "schedule_not_allowed")
        account = _account(db, actor, p)
        source_id = ensure_source(db, actor, account, item.scope, platform)
        db.execute(
            """UPDATE data.sources SET access_status='identity_verified'
            WHERE id=%s AND access_status='unverified'""",
            (source_id,),
        )
    source = visible_source(db, actor, source_id)
    sid = str(source_id)
    db.execute(
        f"""SELECT a.platform,a.external_account_id,{FOLLOWING} AS subscribed
                  FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id WHERE s.id=%s""",
        (actor.user_id, sid),
    )
    state = db.fetchone()
    platform = state["platform"]
    reply = {
        "source_id": sid,
        "account_id": source["account_id"],
        "subscribed": action != "unsubscribe",
        "initial_job_id": None,
        "job_status": None,
        "content_id": None,
        "result": None,
        "reason_code": None,
    }
    if create and platform == "xiaohongshu" and p.get("reader") == "local_browser":
        reply["reader"] = "local_browser"
    if action == "unsubscribe":
        if state["subscribed"]:
            db.execute(
                """UPDATE data.source_subscriptions SET is_following=false
                     WHERE source_id=%s AND user_id=%s""",
                (sid, actor.user_id),
            )
            record(db, actor, sid, "unsubscribe")
            stop_outstanding(db, sid)
        return 200, reply
    if source["business_status"] == "archived":
        raise HTTPException(409, "archived")
    if isinstance(item, Work):
        if platform != "douyin":
            raise HTTPException(422, "douyin_work_required")
        if (
            not state["subscribed"]
            or source["business_status"] != "active"
            or source["access_status"] in ("restricted", "unavailable")
        ):
            raise HTTPException(409, "source_inactive")
        if source["scope"] == "organization" and actor.role != "admin":
            raise HTTPException(403, "administrator_required")
        if not state["external_account_id"]:
            raise HTTPException(409, "author_identity_unverified")
        ensure_follow_storage(db, actor, sid, platform, item.storage_days)
        job = enqueue(
            db,
            source_id,
            Trigger(operation_id=uuid5(NAMESPACE_URL, f"work/{actor.user_id}/{item.operation_id}")),
        )
        return 202, {
            **reply,
            "initial_job_id": job["id"],
            "job_status": job["status"],
            "requested_work": item.input,
            "purpose": "specified",
        }
    if state["subscribed"]:
        db.execute(
            """SELECT id,status FROM data.collector_jobs WHERE source_id=%s AND
                   status IN ('queued','running','retrying') AND NOT stop_requested""",
            (sid,),
        )
        job = db.fetchone()
        return 200, {
            **reply,
            "result": "already_following",
            "initial_job_id": job["id"] if job else None,
            "job_status": job["status"] if job else None,
        }
    db.execute(
        """INSERT INTO data.source_subscriptions(org_id,user_id,source_id)
               VALUES(%s,%s,%s) ON CONFLICT(user_id,source_id) DO UPDATE SET is_following=true""",
        (actor.org_id, actor.user_id, sid),
    )
    record(db, actor, sid, "add" if create else "subscribe")
    if item.initial_fetch == "none":
        return 201, {**reply, "result": "saved_only"}
    if source["scope"] == "organization" and actor.role != "admin":
        raise HTTPException(403, "administrator_required")
    if not state["external_account_id"]:
        raise HTTPException(409, "author_identity_unverified")
    wait = item.initial_fetch == "when_fresh"
    if (
        create
        and not wait
        and p.get("reason_code") not in (None, "background_check_required", "manual_only")
    ):
        raise HTTPException(409, p["reason_code"])
    if source["business_status"] != "active" or source["access_status"] in (
        "restricted",
        "unavailable",
    ):
        raise HTTPException(409, "source_inactive")
    settings = _settings(db, actor, platform)
    if not settings["enabled"]:
        raise HTTPException(409, "platform_disabled")
    if platform == "wechat" and settings["collector_type"] != "weixinmp_v2":
        raise HTTPException(409, "background_only")
    ensure_follow_storage(db, actor, sid, platform, item.storage_days)
    if create and item.interval_seconds:
        save_schedule(
            db, source_id, CollectionSchedule(enabled=True, interval_seconds=item.interval_seconds)
        )
    trigger = Trigger(
        operation_id=uuid5(NAMESPACE_URL, f"follow/{actor.user_id}/{item.operation_id}"),
        collector_type="weixinmp_v2" if platform == "wechat" else None,
    )
    job = enqueue(db, source_id, trigger)
    if item.initial_fetch == "specified":
        reply["requested_work"] = p["work_url"]
        reply["purpose"] = "specified"
    if wait:
        db.execute(
            "UPDATE data.collector_jobs SET ready_at=created_at+interval '24 hours' WHERE id=%s",
            (job["id"],),
        )
        reply["result"] = "waiting_for_refresh"
    return 202, {**reply, "initial_job_id": job["id"], "job_status": job["status"]}


def _write(actor, item, action, response, source_id=None):
    fingerprint = sha256(f"{action}/{source_id}/{item.model_dump_json()}".encode()).hexdigest()
    key = (actor.org_id, actor.user_id, str(item.operation_id))
    with database() as db:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("/".join(key),))
        db.execute(
            """SELECT * FROM data.follow_operations
                    WHERE org_id=%s AND user_id=%s AND operation_id=%s""",
            key,
        )
        previous = db.fetchone()
        if previous:
            if fingerprint != previous["request_hash"]:
                raise HTTPException(409, "operation_conflict")
            visible_source(db, actor, previous["source_id"])
            response.status_code = previous["response_code"]
            return previous["response"]
        try:
            code, reply = _apply(db, actor, item, action, source_id)
            db.execute(
                """INSERT INTO data.follow_operations(org_id,user_id,operation_id,
                        request_hash,source_id,response_code,response) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (*key, fingerprint, reply["source_id"], code, Json(reply)),
            )
        except UniqueViolation as exc:
            raise HTTPException(409, "identity_conflict") from exc
        response.status_code = code
        return reply


@router.post(
    "/follows",
    responses={201: {"description": "Saved only"}, 202: {"description": "First fetch queued"}},
)
def confirm(item: Confirm, actor: CurrentActor, response: Response) -> dict:
    """Commit a member's follow and at most one initial job together, or roll back both."""
    return _write(actor, item, "confirm", response)


@router.post("/follows/{source_id}/subscribe")
def subscribe(source_id: UUID, item: Subscribe, actor: CurrentActor, response: Response) -> dict:
    """Restore this member's subscription to a visible source, optionally with explicit collection."""
    return _write(actor, item, "subscribe", response, source_id)


@router.post("/follows/{source_id}/works", status_code=202)
def request_work(source_id: UUID, item: Work, actor: CurrentActor, response: Response) -> dict:
    """Request one public Douyin work. Reject unsupported links or an inactive follow."""
    try:
        url = browser_locator("douyin", item.input)
    except Unavailable as exc:
        raise HTTPException(422, str(exc)) from exc
    if not url or "/user/" in url:
        raise HTTPException(422, "douyin_work_required")
    return _write(actor, item.model_copy(update={"input": url}), "work", response, source_id)


@router.post("/follows/{source_id}/unsubscribe")
def unsubscribe(source_id: UUID, item: Operation, actor: CurrentActor, response: Response) -> dict:
    """Retain articles and other subscribers. Raise HTTP 404 for a private source of another member."""
    return _write(actor, item, "unsubscribe", response, source_id)


def _list(db, actor, *, platform=None, following=None, sid=None, after=None, limit=100):
    db.execute(
        f"""WITH visible AS (SELECT {PROFILE},s.account_id,{FOLLOWING} AS subscribed
        FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
        WHERE {VISIBLE} AND (%s::uuid IS NULL OR s.id=%s) AND (%s::uuid IS NULL OR s.id>%s)
        AND (%s::text IS NULL OR a.platform=%s))
        SELECT v.*,coalesce(p.enabled,false) AS platform_enabled,
        coalesce(q.enabled,false) AND v.platform<>'douyin' AS schedule_enabled,q.interval_seconds,
        EXISTS (SELECT 1 FROM data.follow_operations f WHERE f.source_id=v.source_id)
          AND (SELECT count(*) FROM data.retention_policies pol WHERE pol.source_id=v.source_id
             AND (pol.kind IN ('body','image','video') OR (v.platform<>'x' AND pol.kind='raw')))
             < CASE WHEN v.platform='x' THEN 3 ELSE 4 END AS storage_pending,
        CASE WHEN q.enabled AND v.subscribed AND v.business_status='active' AND p.enabled
             AND v.platform<>'douyin' THEN q.next_run_at END AS next_run_at,
        j.id AS job_id,j.status AS job_status,j.trigger,j.attempts,j.finished_at,
        j.collector_type AS job_collector_type,
        CASE WHEN j.status='retrying' AND NOT j.stop_requested THEN j.ready_at END AS next_retry_at,
        CASE WHEN NOT j.stop_requested AND j.status IN ('failed','retrying')
             THEN t.errors->0->>'stage' END AS failure_stage,
        CASE WHEN j.id IS NULL THEN NULL WHEN EXISTS(
          SELECT 1 FROM data.follow_operations f WHERE f.source_id=v.source_id
            AND f.response->>'initial_job_id'=j.id::text AND f.response ? 'requested_work')
          THEN 'specified' ELSE 'latest_one' END AS purpose,
        CASE WHEN j.stop_requested THEN 'cancelled'
          WHEN j.status='queued' AND w.id IS NOT NULL
              THEN CASE WHEN j.ready_at>now() THEN 'waiting_for_refresh' END
          WHEN j.status='failed' AND w.id IS NOT NULL AND j.created_at<=now()-interval '24 hours'
              THEN 'wechat_refresh_timeout'
          ELSE t.errors->0->>'reason' END AS reason_code,
        CASE WHEN j.status='queued' AND w.id IS NOT NULL AND j.ready_at>now()
             THEN j.ready_at END AS refresh_deadline,
        j.result_content_id AS content_id,j.result_version AS version,j.result_state AS result,
        (SELECT max(done.finished_at) FROM data.collector_jobs done WHERE done.source_id=v.source_id
            AND done.status='succeeded') AS last_success_at,
        (SELECT max(done.finished_at) FROM data.collector_jobs done WHERE done.source_id=v.source_id
          AND done.status='succeeded' AND NOT EXISTS(
              SELECT 1 FROM data.follow_operations f WHERE f.source_id=v.source_id
                AND f.response->>'initial_job_id'=done.id::text AND f.response ? 'requested_work'))
          AS last_latest_check_at,
        (SELECT max(c.collected_at) FROM data.source_contents l JOIN data.contents c ON c.id=l.content_id
         WHERE l.source_id=v.source_id AND c.status='active') AS last_new_content_at
        FROM visible v LEFT JOIN data.collector_schedules q ON q.source_id=v.source_id
        LEFT JOIN data.collector_platform_settings p ON p.org_id=%s AND p.platform=v.platform
        LEFT JOIN LATERAL (SELECT * FROM data.collector_jobs WHERE source_id=v.source_id
             ORDER BY created_at DESC,id DESC LIMIT 1) j ON true
        LEFT JOIN data.collector_attempts t ON t.job_id=j.id AND t.attempt=j.attempts
        LEFT JOIN LATERAL (SELECT j.id WHERE j.collector_type='weixinmp_v2' AND
            ((j.attempts=0 AND EXISTS(SELECT 1 FROM data.follow_operations f
            WHERE f.source_id=v.source_id AND f.response->>'initial_job_id'=j.id::text
            AND f.response->>'result'='waiting_for_refresh')) OR
            t.errors->0->>'reason'='weixinmp_profile_cache_stale')) w ON true
        WHERE (%s::boolean IS NULL OR v.subscribed=%s) AND (%s::boolean IS DISTINCT FROM false OR EXISTS (SELECT 1 FROM data.source_subscriptions h WHERE h.source_id=v.source_id AND h.user_id=%s))
        ORDER BY v.source_id LIMIT %s""",
        (
            actor.user_id,
            actor.org_id,
            actor.user_id,
            sid,
            sid,
            after,
            after,
            platform,
            platform,
            actor.org_id,
            following,
            following,
            following,
            actor.user_id,
            limit,
        ),
    )
    return db.fetchall()


@router.get("/follows")
def follows(
    actor: CurrentActor,
    platform: Platform | None = None,
    state: Literal["following", "unfollowed"] = "following",
    cursor: UUID | None = None,
    limit: int = Query(50, ge=1, le=100),
) -> dict:
    """List the actor's subscriptions, including explicitly unfollowed history on request."""
    with database() as db:
        rows = _list(
            db,
            actor,
            platform=platform,
            following=state == "following",
            after=str(cursor) if cursor else None,
            limit=limit + 1,
        )
        return {
            "items": rows[:limit],
            "next_cursor": rows[limit - 1]["source_id"] if len(rows) > limit else None,
        }


@router.get("/follows/{source_id}/status")
def status(source_id: UUID, actor: CurrentActor) -> dict:
    """Read actual collector status separately from local import runs. Raise 404 when invisible."""
    with database() as db:
        rows = _list(db, actor, sid=str(source_id))
        if not rows:
            raise HTTPException(404, "source_not_found")
        return rows[0]


@router.get("/follows/{source_id}/contents")
def articles(
    source_id: UUID,
    actor: CurrentActor,
    cursor: UUID | None = None,
    limit: int = Query(30, ge=1, le=100),
) -> dict:
    """List only this source's active article metadata. Other members' private links are excluded."""
    with database() as db:
        visible_source(db, actor, source_id)
        anchor = str(cursor) if cursor else None
        db.execute(
            """WITH scoped AS (SELECT c.id,c.title,c.author_name,c.platform,c.version,
                c.source_url,c.published_at,c.collected_at,coalesce(c.published_at,c.collected_at) AS display_time
                FROM data.source_contents l JOIN data.contents c ON c.id=l.content_id
                WHERE l.source_id=%s AND c.status='active')
            SELECT * FROM scoped WHERE %s::uuid IS NULL OR (display_time,id) <
                (SELECT display_time,id FROM scoped WHERE id=%s)
            ORDER BY display_time DESC,id DESC LIMIT %s""",
            (str(source_id), anchor, anchor, limit + 1),
        )
        rows = db.fetchall()
        return {
            "items": rows[:limit],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        }
