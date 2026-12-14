"""Resolve only verified public WeChat URL variants within one subscribed source."""

from datetime import datetime
from unicodedata import normalize

from scripts.wechat_articles import article_id


def _plain(value: str) -> str:
    return "".join(c for c in normalize("NFKC", value or "").casefold() if c.isalnum())


def _same_minute_variants(a: dict, b: dict) -> bool:
    return (
        a["source_id"] == b["source_id"]
        and (":" in a["external_content_id"]) != (":" in b["external_content_id"])
        and a["published_at"] is not None
        and b["published_at"] is not None
        and a["published_at"].replace(second=0, microsecond=0)
        == b["published_at"].replace(second=0, microsecond=0)
    )


def _same_title(a: dict, b: dict) -> bool:
    title = _plain(a["title"])
    return bool(title) and title == _plain(b["title"])


def _possible_revision(a: dict, b: dict) -> bool:
    """Hold a likely retitle for review. Similarity never authorizes an alias."""
    if not _same_minute_variants(a, b):
        return False
    if _same_title(a, b):
        return True
    left, right = _plain(a["body_text"]), _plain(b["body_text"])
    if min(len(left), len(right)) < 256 or min(len(left), len(right)) < 0.85 * max(
        len(left), len(right)
    ):
        return False

    # Bound the memory used for comparing very long documents. Eight-character
    # shingles survive small edits and insertions, unlike positional comparisons.
    def shingles(text: str) -> set[str]:
        samples = (text,) if len(text) <= 8192 else (text[:4096], text[-4096:])
        return {part[i : i + 8] for part in samples for i in range(len(part) - 7)}

    x, y = shingles(left), shingles(right)
    return len(x & y) >= 0.85 * len(x | y)


def equivalent(a: dict, b: dict) -> bool:
    """Match long to short only with independent source, title, minute and body evidence."""
    if not _same_minute_variants(a, b) or not _same_title(a, b):
        return False
    body = _plain(a["body_text"])
    return len(body) >= 80 and body == _plain(b["body_text"])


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
        if exact and exact["id"] != mapped["id"]:
            raise ValueError("ambiguous_article_identity")
        if not _same_title(mapped, article):
            raise ValueError("article_title_mismatch")
        if (
            minute
            and mapped["published_at"]
            and mapped["published_at"].replace(second=0, microsecond=0)
            != datetime.fromisoformat(minute).replace(second=0, microsecond=0)
        ):
            raise ValueError("article_publication_mismatch")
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
    if (
        reject_collision
        and exact is None
        and any(
            r["status"] == "active"
            and not r["body_erased_at"]
            and r["visible"]
            and _possible_revision(evidence, r)
            for r in rows
        )
    ):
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
