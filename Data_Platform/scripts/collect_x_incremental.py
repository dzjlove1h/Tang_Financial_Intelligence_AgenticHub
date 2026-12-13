"""Ingest at most the newest attributable public post of one active X follow."""

import argparse
import json
import os
import re
import ssl
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from uuid import UUID

from app import object_store
from app.db import database
from app.providers import ProviderUnavailable
from app.x_archive import ARCHIVE_BUCKET
from scripts.archive_x_media import archive_report
from scripts.collect_x_history import INDEXES, IndexPage
from scripts.collect_x_media import inspect
from scripts.collector_timing import measure_stage
from scripts.x_offmedian import matching_quote, profile_posts
from scripts.x_persistence import SOURCES, VERIFIED, needs_intake, normalize, persist, receipts
from scripts.x_post_media import BASE
from scripts.x_public_io import ROOT, PublicIndex, write_json


def _fetch(index, handle):
    base = INDEXES[index]
    try:
        html = PublicIndex(base).fetch(base + handle)
        page = IndexPage(index, handle)
        page.feed(html)
        page.close()
        related = []
        if index == "offmedian":
            page.posts.update(profile_posts(html, handle))
            related = list(
                dict.fromkeys(
                    h.casefold()
                    for h in re.findall(r'href="/kol/([a-zA-Z0-9_]{1,15})"', html)
                    if h.casefold() != handle
                )
            )
        return page.posts, "ok" if page.posts else "no_matching_posts", related
    except HTTPError as exc:
        return {}, f"http_{exc.code}", []
    except (HTTPException, OSError, ValueError) as exc:
        code = (
            "tls_error" if isinstance(getattr(exc, "reason", exc), ssl.SSLError) else "fetch_failed"
        )
        return {}, code, []


def discover(handle: str) -> tuple[list[dict], dict]:
    """Choose one largest numeric ID across public profiles, independent of card ranking."""
    with ThreadPoolExecutor(max_workers=len(INDEXES)) as pool:
        futures = {name: pool.submit(_fetch, name, handle) for name in INDEXES}
    pages, statuses, related = {}, {}, {}
    for name, future in futures.items():
        pages[name], statuses[name], related[name] = future.result()
    key = max((key for page in pages.values() for key in page), key=int, default=None)
    observations = [page[key] for page in pages.values() if key in page]
    if observations:
        observations[0]["related"] = related.get("offmedian", [])
    return observations, statuses


def _failure(stage, reason, key=None, retryable=False):
    return {
        "errors": [{"stage": stage, "reason": reason, "external_id": key, "retryable": retryable}]
    }


def _corroborate(observation, source):
    names = observation.get("related", [])
    if not names:
        return None
    with database() as cursor:
        cursor.execute(
            SOURCES
            + " AND s.org_id=%s AND coalesce(s.owner_id,s.created_by)=%s AND lower(a.handle)=ANY(%s)",
            (source["org_id"], source["actor_id"], names),
        )
        follows = {r["handle"] for r in cursor.fetchall()}
    peer = next((name for name in names if name in follows), None)
    if not peer:
        return None
    base = INDEXES["offmedian"]
    try:
        return matching_quote(PublicIndex(base).fetch(base + peer), observation)
    except (HTTPException, OSError, ValueError):
        return None


def _detail(observations, source, key):
    handle = source["handle"]
    for row in observations:
        if row.get("status") in VERIFIED:
            return row, "public_profile"
        if row.get("error"):
            raise ValueError(row["error"])
    # Reuse a verified attachment list only for the exact ID just observed on a live page.
    cache = ROOT / ".local" / "x-history" / "media" / handle / f"{key}.json"
    detail = json.loads(cache.read_text(encoding="utf-8")) if cache.is_file() else {}
    origin = "verified_cache"
    if detail.get("schema_version") != 2 or detail.get("detail_url") != BASE + key:
        detail = {}
    if detail.get("status") not in VERIFIED | {"author_mismatch"}:
        if match := _corroborate(observations[0], source):
            return match, "corroborated_quote"
        detail = inspect(PublicIndex(BASE), key, handle)
        origin = "public_detail"
    return {**detail, **observations[0]}, origin


def collect_source(source_id: UUID, output: Path) -> dict:
    """Read the live index, skip replays and persist a verified post. Report safe error codes."""
    with database() as cursor:
        cursor.execute(SOURCES + " AND s.id=%s", (str(source_id),))
        source = cursor.fetchone()
    if not source or not re.fullmatch(r"[a-z0-9_]{1,15}", source["handle"] or ""):
        return _failure("discovery", "x_source_handle_required")
    handle = source["handle"]
    with measure_stage("discovery"):
        observations, indexes = discover(handle)
        transient = any(
            status not in {"ok", "no_matching_posts", "http_404", "http_403"}
            for status in indexes.values()
        )
        if not observations or transient:
            # An incomplete discovery round can put an older, high-ranking post ahead of newer work.
            reason = "x_public_indexes_unavailable" if transient else "x_no_verified_candidates"
            return {"indexes": indexes, **_failure("discovery", reason, retryable=transient)}
        key = observations[0]["post_id"]
        result = {"indexes": indexes, "external_id": key}
        with database() as cursor:
            if not needs_intake(cursor, source_id, key):
                return {**result, "inserted": 0, "errors": [], "state": "unchanged"}
    stage = "detail"
    try:
        with measure_stage("detail"):
            row, origin = _detail(observations, source, key)
            if row.get("status") not in VERIFIED:
                reason = row.get("reason") or row["status"]
                retry = row["status"] == "fetch_failed" and reason not in {
                    "http_403",
                    "http_404",
                    "robots_disallowed",
                }
                if not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", reason):
                    reason = "x_detail_unavailable"
                return {**result, **_failure(stage, reason, key, retry)}
            post = normalize(row, observations)
            result.update(
                origin=origin, published_at=post.published.isoformat(), body_chars=len(post.body)
            )
        stage = "archive"
        entries = {}
        if post.assets:
            with measure_stage(stage):
                with database() as cursor:
                    cursor.execute(
                        """SELECT 1 FROM data.retention_policies
                        WHERE source_id=%s AND kind=ANY(%s) AND NOT storage_allowed LIMIT 1""",
                        (str(source_id), sorted({"body"} | {a["kind"] for a in post.assets})),
                    )
                    if cursor.fetchone():
                        return {**result, **_failure(stage, "x_storage_not_allowed", key)}
                object_store.ensure_bucket()
                objects = archive_report(output, [row])
                entries = receipts({"bucket": ARCHIVE_BUCKET, "objects": objects}, post)
        stage = "ingestion"
        result.update(persist(source_id, source["org_id"], post, entries))
        return result
    except ProviderUnavailable:
        return {**result, **_failure(stage, "x_provider_unavailable", key)}
    except (ValueError, OSError) as exc:
        reason = (
            str(exc) if re.fullmatch(r"x_\w{1,60}", str(exc), re.ASCII) else f"x_{stage}_failed"
        )
        return {**result, **_failure(stage, reason, key, stage == "archive")}


def main() -> None:
    """Run one collector task with an optional additional local CA. Preserve TLS verification."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_id", type=UUID)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as folder:
        if extra := os.getenv("DP_X_CA_FILE"):
            pem = Path(extra).read_bytes()
            if b"PRIVATE KEY" in pem or b"BEGIN CERTIFICATE" not in pem:
                raise ValueError("invalid_x_ca")
            trust = Path(folder) / "trust.pem"
            trust.write_bytes(
                Path(ssl.get_default_verify_paths().cafile).read_bytes() + b"\n" + pem
            )
            os.environ["SSL_CERT_FILE"] = str(trust)
        report = collect_source(args.source_id, args.output)
    write_json(args.output / "latest.json", report)
    print(json.dumps(report))
    raise SystemExit(int(bool(report["errors"])))


if __name__ == "__main__":
    main()
