"""Read-only retrieval over explicitly released version bindings. No job submission."""

import os
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from fastapi import HTTPException
from psycopg2.extras import Json
from pydantic import BaseModel, ConfigDict, Field

from . import manual_evidence
from .analysis_config import AnalysisSettings
from .auth import Actor
from .db import database
from .fusion_inputs import Material, material

MAX_VERSIONS = 12


class EvidenceSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")
    content_id: UUID | None = None
    version: int | None = Field(default=None, ge=1, le=2147483647, strict=True)
    limit: int = Field(default=10, ge=1, le=20, strict=True)


def _scope(db, actor: Actor, purpose: str) -> set[tuple[str, UUID, int]]:
    config = AnalysisSettings.from_env()
    if os.getenv("DP_MM_EVIDENCE_TOOLS") != "allowlist" or config.mode != "manual_allowlist":
        raise HTTPException(403, "evidence_tools_disabled")
    db.execute(
        """SELECT 1 FROM identity.memberships WHERE org_id=%s AND user_id=%s
           AND (status='active' OR (status='legacy' AND legacy_until>clock_timestamp()))""",
        (actor.org_id, actor.user_id),
    )
    if not db.fetchone():
        raise HTTPException(403, "membership_changed")
    grants = set(s.strip() for s in os.getenv("DP_MM_EVIDENCE_GRANTS", "").split(","))
    allowed = set()
    for entry in config.scope.split(","):
        try:
            sid, cid, version = entry.strip().split("/")
            source = str(UUID(sid))
            key = (source, UUID(cid), int(version))
        except ValueError:
            continue
        if (
            0 < key[2] <= 2147483647
            and config.permits(*key)
            and f"{actor.org_id}/{actor.user_id}/{source}/{purpose}" in grants
        ):
            allowed.add(key)
    if len(allowed) > MAX_VERSIONS:
        raise HTTPException(503, "reduce_evidence_scope")
    return allowed


def _load(db, actor: Actor, key: tuple[str, UUID, int]) -> Material | None:
    sid, cid, v = key
    try:
        source = material(db, actor, cid, v)
        if os.getenv("DP_MM_SEARCH_MANUAL") == "true":
            try:
                scope = manual_evidence.capture(db, actor, cid, v)
            except HTTPException as exc:
                if exc.status_code not in (403, 404):
                    raise
            else:
                if scope.prior or manual_evidence.hits(db, scope):
                    source = manual_evidence.collect(db, scope)
    except HTTPException as exc:
        if exc.status_code not in (403, 404):
            raise
        return None
    return source if source.manifest.source_id == sid else None


def _rank(db, source: Material, req: EvidenceSearch) -> list:
    db.execute(
        """WITH params AS (SELECT lower(%s) q, plainto_tsquery('simple', %s) terms),
           docs AS (SELECT ord, body, strpos(lower(body),q) pos,
                    to_tsvector('simple',body) vec, terms
                    FROM jsonb_array_elements_text(%s::jsonb) WITH ORDINALITY t(body,ord), params)
           SELECT ord-1 AS i, pos, ts_rank_cd(vec,terms) AS rank FROM docs
           WHERE pos>0 OR vec @@ terms
           ORDER BY (pos>0) DESC, rank DESC, ord LIMIT %s""",
        (req.query, req.query, Json([u["text"] for u in source.units]), req.limit),
    )
    return db.fetchall()


def _excerpt(db, source: Material, unit: dict, offset: int) -> dict:
    manifest = source.manifest
    db.execute(
        """SELECT snapshot->>'source_url' AS source_url, snapshot->>'published_precision' AS published_precision
           FROM data.content_versions WHERE content_id=%s AND version=%s""",
        (manifest.content_id, manifest.version),
    )
    origin = db.fetchone()
    url = None
    if origin["source_url"]:
        try:
            parts = urlsplit(origin["source_url"])
            if parts.scheme in {"https", "http"} and parts.hostname and not parts.username:
                params = [
                    (k, v)
                    for k, v in parse_qsl(parts.query, max_num_fields=48)
                    if k in {"__biz", "mid", "idx", "sn"} and parts.hostname == "mp.weixin.qq.com"
                ]
                url = urlunsplit(parts._replace(fragment="", query=urlencode(params)))
        except ValueError:
            pass
    location = {
        k: v
        for k, v in unit["location"].items()
        if k
        in {
            "ordinal",
            "role",
            "paragraph_id",
            "start",
            "offset",
            "length",
            "page_no",
            "bbox",
            "start_ms",
            "end_ms",
            "track",
            "origin",
            "precision",
            "tile",
            "evidence_type",
            "first_word",
            "last_word",
        }
        and v is not None
    }
    text = unit["text"]
    return {
        "content_id": manifest.content_id,
        "source_id": manifest.source_id,
        "version": manifest.version,
        "platform": source.header["platform"],
        "author": source.header["author"],
        "published_at": source.header["published_at"],
        "published_precision": origin["published_precision"],
        "source_url": url,
        "evidence_id": unit["id"],
        "kind": unit["kind"],
        "quality": unit["quality"],
        "excerpt": text[offset : offset + 240],
        "excerpt_offset": offset,
        "truncated": offset > 0 or len(text) > 240,
        "location": location,
        "coverage": source.coverage["state"],
        "gaps": sorted({g["reason"] for g in source.coverage["gaps"]}),
        "visual_semantics": source.coverage["visual_semantics"],
    }


def search_units(
    actor: Actor, req: EvidenceSearch, *, purpose: Literal["search", "bot"] = "search"
) -> dict:
    """Rank only granted evidence. Recheck in a fresh transaction, omitting stale hits."""
    hits = []
    with database() as db:
        db.execute("SET LOCAL statement_timeout='3s'")
        for key in sorted(_scope(db, actor, purpose)):
            if (req.content_id and key[1] != req.content_id) or (
                req.version and key[2] != req.version
            ):
                continue
            source = _load(db, actor, key)
            if not source:
                continue
            stamp = source.fingerprint
            for row in _rank(db, source, req):
                i = row["i"]
                hits.append((row["pos"] == 0, -row["rank"], key, i, stamp, max(0, row["pos"] - 61)))
    items = []
    with database() as db:
        live = _scope(db, actor, purpose)
        verified = {}
        for _, _, key, i, stamp, offset in sorted(hits)[: req.limit]:
            if key not in live:
                continue
            if key not in verified:
                source = _load(db, actor, key)
                verified[key] = source if source and source.fingerprint == stamp else None
            if source := verified[key]:
                items.append(_excerpt(db, source, source.units[i], offset))
    return {"items": items}


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_id: UUID
    version: int = Field(ge=1, le=2147483647, strict=True)
    evidence_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    excerpt_offset: int = Field(default=0, ge=0, lt=2000, strict=True)


def resolve_unit(actor: Actor, ref: EvidenceReference) -> dict:
    """Reopen one citation under the Bot grant. Hide missing and inaccessible items alike."""
    with database() as db:
        for key in _scope(db, actor, "bot"):
            if key[1:] != (ref.content_id, ref.version):
                continue
            source = _load(db, actor, key)
            if not source:
                continue
            for unit in source.units:
                if unit["id"] == ref.evidence_id and ref.excerpt_offset < len(unit["text"]):
                    if key not in _scope(db, actor, "bot"):
                        break
                    fresh = _load(db, actor, key)
                    if fresh and fresh.fingerprint == source.fingerprint:
                        return _excerpt(db, fresh, unit, ref.excerpt_offset)
    raise HTTPException(404, "evidence_unavailable")
