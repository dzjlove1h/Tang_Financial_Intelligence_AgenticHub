"""Resolve only verified public WeChat URL variants within one subscribed source."""

from datetime import datetime
from unicodedata import normalize

from scripts.wechat_articles import article_id


def _plain(value: str) -> str:
    return "".join(c for c in normalize("NFKC", value or "").casefold() if c.isalnum())


def _same_slot(a: dict, b: dict) -> bool:
    return (
        a["source_id"] == b["source_id"]
        and (":" in a["external_content_id"]) != (":" in b["external_content_id"])
        and bool(_plain(a["title"]))
        and _plain(a["title"]) == _plain(b["title"])
        and a["published_at"] is not None
        and b["published_at"] is not None
        and a["published_at"].replace(second=0, microsecond=0)
        == b["published_at"].replace(second=0, microsecond=0)
    )


def equivalent(a: dict, b: dict) -> bool:
    """Match long to short only with independent source, title, minute and body evidence."""
    body = _plain(a["body_text"])
    return _same_slot(a, b) and len(body) >= 80 and body == _plain(b["body_text"])


def resolve(
    cur, source_id: str, article: dict, *, verified: bool = False, reject_collision: bool = False
) -> dict | None:
    """Return a unique source-local match. Never combine a same-title collision alone."""
    key = article["article_id"]
    if article_id(article["article_url"]) != key:
        raise ValueError("article_identity_mismatch")
    minute = (
        article.get("published_at")
        if verified and article.get("published_precision") == "minute"
        else None
    )
    cur.execute(
        """SELECT c.id,c.source_id,c.external_content_id,c.title,c.published_at,c.body_text,
                  c.version,c.source_url,c.status,v.body_erased_at,
                  v.snapshot ? 'reading_layout' AS layout,
                  data.body_visible(c.source_id,c.id,c.version) AS visible,
                  (al.content_id IS NOT NULL) AS mapped
           FROM data.contents c JOIN data.content_versions v ON v.content_id=c.id AND v.version=c.version
           LEFT JOIN data.wechat_article_aliases al ON al.source_id=c.source_id
                  AND al.content_id=c.id AND al.article_key=%s
           WHERE c.source_id=%s AND c.platform='wechat'
             AND (c.external_content_id=%s OR al.content_id IS NOT NULL OR c.title=%s OR
                  date_trunc('minute',c.published_at)=date_trunc('minute',%s::timestamptz))""",
        (key, source_id, key, article["title"], minute),
    )
    rows = cur.fetchall()
    exact = next((r for r in rows if r["external_content_id"] == key), None)
    mapped = next((r for r in rows if r["mapped"]), None)
    for r in (exact, mapped):
        if r and (r["status"] != "active" or r["body_erased_at"] or not r["visible"]):
            raise ValueError("withdrawn_article")
    if mapped:
        return mapped
    if exact and exact["layout"]:
        return exact
    evidence = exact
    if verified and article.get("published_precision") == "minute":
        evidence = dict(
            source_id=source_id,
            external_content_id=key,
            published_at=datetime.fromisoformat(article["published_at"]),
            title=article["title"],
            body_text=article["public_text"],
        )
    if evidence is None:
        return None
    matches = [
        r
        for r in rows
        if r["status"] == "active"
        and not r["body_erased_at"]
        and r["visible"]
        and equivalent(evidence, r)
    ]
    if len(matches) > 1:
        raise ValueError("ambiguous_article_identity")
    if matches and (matches[0]["layout"] or not exact):
        return matches[0]
    if reject_collision and exact is None and any(_same_slot(evidence, r) for r in rows):
        # Same-minute lookalikes must not create a second record or overwrite old media.
        raise ValueError("ambiguous_article_identity")
    return exact


def bind(cur, source_id: str, key: str, content_id: str) -> None:
    """Bind a verified variant atomically. A conflicting previous mapping fails closed."""
    cur.execute(
        """INSERT INTO data.wechat_article_aliases AS a(source_id,article_key,content_id)
           VALUES(%s,%s,%s) ON CONFLICT(source_id,article_key) DO UPDATE
           SET content_id=excluded.content_id WHERE a.content_id=excluded.content_id RETURNING content_id""",
        (source_id, key, content_id),
    )
    if not cur.fetchone():
        raise ValueError("ambiguous_article_identity")
