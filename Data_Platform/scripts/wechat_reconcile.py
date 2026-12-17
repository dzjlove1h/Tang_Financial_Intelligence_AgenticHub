"""Confirm a client long link against a single short-link archive before binding either identity."""

import hashlib
import json
from contextlib import closing
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app import object_store
from scripts.wechat_articles import article_id
from scripts.wechat_card import cover_key, matches_link
from scripts.wechat_identity import _plain, bind

SHANGHAI = ZoneInfo("Asia/Shanghai")


def wants_proof(cur, source_id: str, link: dict) -> bool:
    """Request local evidence only for a potential same-source long/short collision."""
    if ":" not in (article_id(link["url"]) or "") or not link.get("accountId"):
        return False
    cur.execute(
        """SELECT 1 FROM data.contents WHERE source_id=%s AND platform='wechat'
           AND title=%s AND position(':' in external_content_id)=0
           AND (published_at AT TIME ZONE 'Asia/Shanghai')::date=%s LIMIT 1""",
        (source_id, link["title"], link["publishedAt"]),
    )
    return bool(cur.fetchone())


def _archived_author(row: dict, uid: str) -> bool:
    # Historic sources can lack an account ID. The content-addressed raw object must
    # independently attest to the old URL, title, timestamp and the same native ID.
    key = row["object_key"]
    if not key or not row["sha256"] or not key.endswith(f"/raw-{row['sha256']}.json"):
        return False
    result = object_store.client().get_object(Bucket=object_store.BUCKET, Key=key)
    with closing(result["Body"]) as body:
        raw = body.read(16_000_001)
    if len(raw) > 16_000_000 or hashlib.sha256(raw).hexdigest() != row["sha256"]:
        return False
    data = json.loads(raw)
    if data.get("article_id") != row["external_content_id"]:
        return False
    observations = data.get("observations", {}).values()
    if any(o.get("collector_account_id") not in (None, "", uid) for o in observations):
        return False
    return any(
        o.get("collector_account_id") == uid
        and o.get("account") == row["display_name"]
        and o.get("article_url") == row["source_url"]
        and o.get("title") == row["title"]
        and o.get("published_precision") == "minute"
        and datetime.fromisoformat(o["published_at"]) == row["published_at"]
        for o in observations
    )


def corroborates(row: dict, link: dict, card: dict, incoming: dict) -> bool:
    """Check author, key, clock and cover. Only a verified empty placeholder can lack a cover."""
    if not matches_link(card, link) or row["display_name"] != link["account"]:
        return False
    if row["external_account_id"] and row["external_account_id"] != link["accountId"]:
        return False
    title = _plain(row["title"])
    if not title or title != _plain(link["title"]) or title != _plain(card["title"]):
        return False
    stamp = datetime.fromtimestamp(card["published"], UTC)
    if stamp.astimezone(SHANGHAI).date().isoformat() != link["publishedAt"]:
        return False
    minute = stamp.replace(second=0, microsecond=0)
    if row["published_at"].replace(second=0, microsecond=0) != minute:
        return False
    if (
        incoming.get("published_precision") == "minute"
        and datetime.fromisoformat(incoming["published_at"]).replace(second=0, microsecond=0)
        != minute
    ):
        return False
    if row["layout"]:
        cover = cover_key(row["cover"] or "")
        return bool(cover and cover in card["covers"] and stamp == row["published_at"])
    # Only fill a previously empty, media-free, minute-precision row. A text
    # fragment or a different revision with no cover still needs review.
    return bool(
        row["empty"]
        and row["precision"] == "minute"
        and incoming.get("public_text", "").strip()
        and incoming.get("published_precision") == "minute"
        and incoming.get("collector_account_id") == link["accountId"]
        and incoming.get("article_id") == article_id(link["url"])
        and _plain(incoming["title"]) == title
    )


def bind_card(cur, source_id: str, link: dict, card: dict, incoming: dict) -> str | None:
    """Bind a unique, verified variant while the caller holds the source lock. Fail closed."""
    key = article_id(link["url"])
    if not key or not matches_link(card, link):
        raise ValueError("ambiguous_article_identity")
    cur.execute(
        """SELECT c.id,c.title,c.published_at,c.source_url,c.external_content_id,
                  c.status='active' AND v.body_erased_at IS NULL
                    AND data.body_visible(c.source_id,c.id,c.version) AS visible,
                  a.display_name,a.external_account_id,
                  v.snapshot ? 'reading_layout' AS layout,v.snapshot->>'published_precision' AS precision,
                  coalesce(c.body_text,'')='' AND coalesce(v.snapshot->>'body_text','')=''
                    AND coalesce(v.snapshot->'wechat_media','[]')='[]'
                    AND NOT EXISTS (SELECT 1 FROM data.content_objects o WHERE o.content_id=c.id
                      AND o.version=c.version AND o.kind<>'raw') AS empty,
                  raw.object_key,raw.sha256,
                  (SELECT o.source_url FROM data.content_objects o WHERE o.content_id=c.id
                     AND o.version=c.version AND o.presentation->>'role'='cover'
                     AND o.status='ready' LIMIT 1) AS cover
           FROM data.contents c JOIN data.sources s ON s.id=c.source_id
           JOIN data.source_accounts a ON a.id=s.account_id
           JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
           LEFT JOIN data.content_objects raw ON raw.content_id=c.id AND raw.version=c.version
             AND raw.object_key=c.raw_object_key AND raw.kind='raw' AND raw.status='ready'
             AND (raw.expires_at IS NULL OR raw.expires_at>now())
           WHERE c.source_id=%s AND c.platform='wechat' AND s.business_status='active'
             AND (c.external_content_id=%s OR date_trunc('minute',c.published_at)=
                      date_trunc('minute',to_timestamp(%s)))
           FOR UPDATE OF c""",
        (source_id, key, card["published"]),
    )
    rows = cur.fetchall()
    if not rows:
        # A different issue on the same day may carry the same headline.
        return None
    if len(rows) != 1:
        raise ValueError("ambiguous_article_identity")
    row = rows[0]
    if not row["visible"]:
        raise ValueError("withdrawn_article")
    if not row["layout"] and not incoming.get("public_text"):
        return None
    if (
        ":" in row["external_content_id"]
        or article_id(row["source_url"]) != row["external_content_id"]
        or not corroborates(row, link, card, incoming)
        or not _archived_author(row, link["accountId"])
    ):
        raise ValueError("ambiguous_article_identity")
    cur.execute(
        """SELECT 1 FROM data.wechat_article_aliases WHERE source_id=%s
                   AND content_id=%s AND article_key<>%s AND position(':' in article_key)>0""",
        (source_id, row["id"], key),
    )
    if cur.fetchone():
        raise ValueError("ambiguous_article_identity")
    bind(cur, source_id, key, row["id"])
    return row["id"]
