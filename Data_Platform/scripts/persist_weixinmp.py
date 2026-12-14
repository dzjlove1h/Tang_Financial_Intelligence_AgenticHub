"""Resolve a configured WeChat source and persist the Windows collector's JSON from stdin."""

import argparse
import json
import sys
from uuid import UUID

from app.db import database
from scripts.collector_timing import measure_stage


def followed_sources() -> dict[str, str]:
    """Find unambiguous active WeChat sources with a followed subscription and storage permissions."""
    with database() as cursor:
        cursor.execute(
            """SELECT a.display_name, min(s.id::text) AS source_id
               FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
               WHERE a.platform='wechat' AND s.business_status='active'
                 AND EXISTS(SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)
               GROUP BY a.display_name HAVING count(*)=1
                 AND bool_and((SELECT count(*) FROM data.retention_policies p WHERE p.source_id=s.id
                                    AND p.kind IN ('body','raw') AND p.storage_allowed)=2)"""
        )
        return {r["display_name"]: r["source_id"] for r in cursor.fetchall()}


def describe(source_id: str) -> dict:
    """Resolve an active followed source or raise ValueError."""
    with database() as cursor:
        cursor.execute(
            """SELECT a.display_name AS account,a.external_account_id,
                      coalesce(p.storage_allowed,false) AS body_storage,
                      coalesce(r.storage_allowed,false) AS raw_storage
               FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
               LEFT JOIN data.retention_policies p ON p.source_id=s.id AND p.kind='body'
               LEFT JOIN data.retention_policies r ON r.source_id=s.id AND r.kind='raw'
               WHERE s.id=%s AND a.platform='wechat' AND s.business_status='active'
                 AND EXISTS (SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)""",
            (source_id,),
        )
        source = cursor.fetchone()
    if not source:
        raise ValueError("active_followed_wechat_source_required")
    if not source.pop("body_storage") or not source.pop("raw_storage"):
        raise ValueError("wechat_body_and_raw_storage_policies_required")
    return dict(source)


def ingest(
    source_id: str,
    payload: object,
    account_id: str | None = None,
    *,
    resolve_detail: bool = True,
    repair: bool = False,
) -> dict:
    """Accept one export and return its collection run and archive result."""
    # A pre-search describe should not import the media, storage and parsing stack.
    from scripts.persist_wechat_history import persist
    from scripts.wechat_article_detail import fetch_detail, verified_detail
    from scripts.weixinmp_adapter import observation

    with measure_stage("detail"):
        source = describe(source_id)
        stored_id = source["external_account_id"]
        if stored_id and account_id and stored_id != account_id:
            raise ValueError("configured_account_id_mismatch")
        article = observation(payload, source["account"], stored_id or account_id)
        export_body_chars = len(article["public_text"])
        if resolve_detail and "readingPage" in payload:
            try:
                article = verified_detail(article, payload["readingPage"])
            except ValueError as error:
                # An unverified page cannot replace a previously validated desktop export.
                if repair or not article["public_text"]:
                    raise
                reason = str(error)
                article.update(
                    media_status="detail_unavailable",
                    detail_error=reason
                    if reason.isascii() and reason.isidentifier()
                    else "invalid_page",
                )
        elif repair:
            raise ValueError("verified_reading_page_required")
        elif resolve_detail and "readingError" in payload:
            failure = payload["readingError"]
            if failure not in (
                "request_failed",
                "redirect",
                "http_error",
                "article_body_missing",
                "response_too_large",
            ):
                raise ValueError("invalid_export")
            article.update(media_status="detail_unavailable", detail_error=failure)
        elif resolve_detail:
            article = fetch_detail(article)
    key = article["article_id"]
    state = {
        "account": source["account"],
        "articles": {key: {"observations": {"weixinmp": article}}},
    }
    result = persist(state, False, retry_missing=True, source_id=source_id, reading_repair=repair)
    return {
        "source_id": source_id,
        "article_id": key,
        "article_url": article["article_url"],
        "export_body_chars": export_body_chars,
        "body_chars": len(article["public_text"]),
        "body_available": bool(article["public_text"]),
        "image_references": sum(asset["role"] == "image" for asset in article["assets"]),
        "media_status": article["media_status"],
        "media_references": len(article["assets"]),
        "detail_source": article.get("detail_source", "discovery_export"),
        "detail_error": article.get("detail_error"),
        **result,
    }


def main() -> int:
    """Read one bounded JSON document and emit a machine-readable result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("describe", "ingest", "followed"))
    parser.add_argument("source_id", type=UUID, nargs="?")
    parser.add_argument("--account-id")
    parser.add_argument("--no-detail", action="store_true")
    parser.add_argument(
        "--reading-repair",
        action="store_true",
        help="Require verified original and avoid queuing paid summaries",
    )
    args = parser.parse_args()
    if args.command != "followed" and args.source_id is None:
        parser.error("Specify a source ID")
    source_id = str(args.source_id)
    try:
        if args.command == "followed":
            result = followed_sources()
        elif args.command == "describe":
            result = describe(source_id)
        else:
            from scripts.weixinmp_adapter import MAX_BYTES

            data = sys.stdin.buffer.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("collector_output_too_large")
            result = ingest(
                source_id,
                json.loads(data),
                args.account_id,
                resolve_detail=not args.no_detail,
                repair=args.reading_repair,
            )
    except (ValueError, UnicodeError) as error:
        # Validation errors may contain the supplied article; emit only a safe reason.
        reason = str(error)
        print(
            json.dumps(
                {
                    "error": reason
                    if reason.isascii() and reason.isidentifier()
                    else "invalid_export"
                }
            )
        )
        return 1
    print(json.dumps(result, ensure_ascii=True))
    return 1 if result.get("failures") else 0


if __name__ == "__main__":
    sys.exit(main())
