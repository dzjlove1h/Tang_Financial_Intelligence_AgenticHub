"""Inspect, replay or repair known WeChat URLs. Defaults to a read-only scope preview."""

import argparse
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from uuid import UUID

import psycopg2
from botocore.exceptions import BotoCoreError, ClientError

from scripts import wechat_repair_store as store
from scripts.persist_wechat_history import ArticleObject, archive_objects
from scripts.wechat_article_detail import identify_page, page_title, structure_page
from scripts.wechat_articles import article_id
from scripts.wechat_cover import mark_repeated_cover
from scripts.wechat_interactive import ArticleBrowser, progress
from scripts.wechat_reading_export import request_page
from scripts.wechat_response import MAX_PAGE, RULE_VERSION, pack_response

FAILURES = (ValueError, OSError, psycopg2.Error, ClientError, BotoCoreError)
RETRY_HTTP = {"request_failed", "http_408", "http_500", "http_502", "http_503", "http_504"}


def _code(error: Exception) -> str:
    if isinstance(error, ValueError) and re.fullmatch("[a-z][a-z0-9_]{1,79}", str(error)):
        return str(error)
    return type(error).__name__


@contextmanager
def _phase(report: dict, name: str) -> Iterator[None]:
    report["phase"] = name
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = round((time.perf_counter() - start) * 1000, 2)
        timings = report["ms"]
        timings[name] = timings.get(name, 0) + elapsed


def _page(row: dict, url: str, args: argparse.Namespace, report: dict) -> tuple[str, dict | None]:
    if args.html_file:
        report["source"] = "file"
        with args.html_file.open("rb") as local:
            data = local.read(MAX_PAGE + 1)
        if len(data) > MAX_PAGE:
            raise ValueError("response_too_large")
        return data.decode("utf-8"), None
    # A refresh can be interrupted even when an older snapshot exists.
    # An explicit request to resume must not succeed by rereading that copy.
    resume = row.get("verification_pending") and getattr(args, "verify_in_browser", False)
    if args.reparse or (row["has_html"] and not args.refresh and not resume):
        report["source"] = "saved"
        return store.saved_response(row, row["source_url"])
    if row.get("verification_pending") and not args.refresh:
        # A previous run already identified this challenge. Never poll the
        # publisher while it is pending, even across independent invocations.
        report["source"] = "checkpoint"
        raise ValueError("verification_required")
    report["source"] = "http"
    for attempt in range(1, args.attempts + 1):
        report["requests"] = attempt
        try:
            return request_page(url, report), None
        except ValueError as error:
            if str(error) not in RETRY_HTTP or attempt == args.attempts:
                raise
            report["last_failure"] = _code(error)
            time.sleep(2 ** (attempt - 1))
    raise ValueError("request_failed")


def _archive(jobs: list[ArticleObject], args: argparse.Namespace, report: dict) -> None:
    remaining = jobs
    terminal = Counter()
    permanent = {
        "http_400",
        "http_401",
        "http_403",
        "http_404",
        "http_410",
        "http_429",
        "archived_media_digest_changed",
        "storage_not_enabled_or_withdrawn",
        "unsupported_media_signature",
        "invalid_wechat_decoration",
        "media_kind_mismatch",
        "unexpected_media_redirect",
    }
    for attempt in range(1, args.attempts + 1):
        if not remaining:
            break
        ready = Counter()
        try:
            failed = archive_objects(
                remaining,
                ready,
                workers=args.workers,
                compare_cover=False,
                reuse_previous=report.get("source") in {"saved", "manifest"}
                and report.get("version", 0) > 1,
            )
        except (OSError, BotoCoreError, ClientError, psycopg2.OperationalError) as error:
            failed = [{"object_id": job.object_id, "error": _code(error)} for job in remaining]
        report["transfers"] += len(remaining)
        report["archived"] = dict(Counter(report["archived"]) + ready)
        if not failed:
            break
        report["last_failure"] = failed[0]["error"]
        ids = set()
        for failure in failed:
            if attempt == args.attempts or failure["error"] in permanent:
                terminal[failure["error"]] += 1
            else:
                ids.add(failure["object_id"])
        remaining = [job for job in remaining if job.object_id in ids]
        if remaining:
            time.sleep(2 ** (attempt - 1))
    if terminal:
        report["failed"] = dict(terminal)
        raise ValueError("wechat_archive_incomplete")


def _manifest_counts(assets: list[dict], report: dict) -> None:
    report["references"] = dict(Counter(a["role"] for a in assets))
    report["reference_only"] = sum(
        not a.get("downloadable", False) for a in assets if a["role"] != "live_notice"
    )


def _prepare(row: dict, args: argparse.Namespace, report: dict) -> dict:
    try:
        with _phase(report, "read"):
            article = store.article_input(row)
            request = row.get("request_url", article["article_url"])
            page, saved = _page(row, request, args, report)
            if saved:
                request = saved["url"]
    except ValueError as error:
        browser = getattr(args, "browser", None)
        if str(error) != "verification_required" or report.get("source") not in {
            "http",
            "checkpoint",
        }:
            raise
        if not browser:
            report.update(phase="deferred", verification="deferred")
            raise
        with _phase(report, "verification"):
            report.update(
                source="browser", last_failure="verification_required", verification="opening"
            )

            def announce(event: str) -> None:
                if event == "verification_waiting":
                    report["verification"] = "waiting"
                progress(event, report["content_id"])
                if args.apply and row["id"]:
                    store.record(row, {**report, "error": "verification_required"})

            announce("browser_opening")
            try:
                page = browser.read(request, args.verification_timeout, announce)
            except KeyboardInterrupt as interrupt:
                report["verification"] = "cancelled"
                raise ValueError("verification_cancelled") from interrupt
            except ValueError as failure:
                report["verification"] = {
                    "verification_timeout": "timed_out",
                    "verification_cancelled": "cancelled",
                }.get(str(failure), "failed")
                raise
            saved = None
            report["browser_status"] = 200
            report["verification"] = "returned" if report["verification"] == "waiting" else "direct"
            progress("article_received", report["content_id"])
    with _phase(report, "identify"):
        if not row["id"]:
            article["title"] = page_title(page)
        # A retained response may have been fetched through an already proven
        # long/short alias. Verify the page against that request, but keep the
        # immutable content key and URL of the existing edition.
        identity = dict(article_url=article["article_url"], article_id=article["article_id"])
        observation = dict(article, article_url=request, article_id=article_id(request))
        try:
            verified = identify_page(observation, page)
        except ValueError as error:
            if (
                str(error) != "article_publication_mismatch"
                or observation.get("published_precision") != "minute"
                or not store.index_timestamp(row)
            ):
                raise
            # An index clock was inferred to be minute-precise from a nonzero
            # time of day. Recheck the signed page against its Shanghai day.
            verified = identify_page({**observation, "published_precision": "day"}, page)
            report["publication_basis"] = "verified_page_same_index_day"
            report["index_delta_seconds"] = int(
                (
                    datetime.fromisoformat(verified["published_at"]) - row["published_at"]
                ).total_seconds()
            )
        article = {**verified, **identity}
    with _phase(report, "capture"):
        response = saved or pack_response(page, request, source=report["source"])
        report["bytes"] = response["size"]
    try:
        with _phase(report, "parse"):
            structured = structure_page(
                {**article, "public_text": row.get("body_text") or ""},
                page,
                response,
                footer_match=lambda url, lines: store.matches_footer(row, url, lines),
            )
            if structured.get("detail_error") == "article_preview_only":
                report["coverage"] = "preview"
                report["warning"] = "article_preview_only"
            report["rules"] = structured["reading_layout"]["rules"]
            report["counts"] = structured["reading_layout"]["counts"]
            if structured.get("css_sizes"):
                report["decoration_candidates"] = len(structured["css_sizes"])
            _manifest_counts(structured["assets"], report)
        with _phase(report, "validate"):
            basis = store.guard_edition(row, structured)
            if basis:
                report["text_basis"] = basis
        return structured
    except ValueError as error:
        # A publisher or document mismatch must never be made a replay source.
        if (
            args.apply
            and row["id"]
            and not row["has_html"]
            and str(error)
            in {
                "article_media_unresolved",
                "article_too_many_blocks",
                "article_layout_too_deep",
                "article_body_too_large",
                "article_text_conflict",
                "article_layout_conflict",
                "article_media_conflict",
            }
        ):
            phase = report["phase"]
            try:
                with _phase(report, "recovery"):
                    _archive([store.recovery_job(row, article, response)], args, report)
                    report["has_html"] = True
            except FAILURES as archive_error:
                report["recovery_error"] = _code(archive_error)
            report["phase"] = phase
        raise


def process(row: dict, args: argparse.Namespace) -> dict:
    """Run one item in isolation. Return a redacted receipt, including recoverable failures."""
    started = time.perf_counter()
    report = dict(
        content_id=str(row["id"]) if row["id"] else None,
        version=row["version"],
        has_html=bool(row["has_html"]),
        rules=RULE_VERSION,
        phase="preview",
        ms={},
        new_versions=0,
        transfers=0,
        requests=0,
        archived={},
    )
    if not args.apply and not args.inspect:
        report["issue"] = row.get("issue")
        return report
    try:
        if args.media_only:
            report["source"] = "manifest"
            _manifest_counts(row["assets"] or [], report)
            if not row["assets"]:
                raise ValueError("no_media_manifest")
            if not args.apply:
                report["phase"] = "inspect"
                return report
            with _phase(report, "manifest"):
                jobs = store.media_jobs(row)
        else:
            if args.apply and row.get("raw_status") == "pending":
                with _phase(report, "recover_raw"):
                    snapshot = store.interrupted_snapshot(row)
                    if snapshot:
                        _archive([snapshot], args, report)
                        current = store.targets([str(row["id"])], None, None, None, 1, None, False)
                        if not current or current[0]["version"] != row["version"]:
                            raise ValueError("article_version_changed")
                        row = {**row, **current[0]}
                        report["has_html"] = bool(row["has_html"])
            article = _prepare(row, args, report)
            if not args.apply:
                report["phase"] = "inspect"
                return report
            with _phase(report, "stage"):
                row, jobs, added = store.stage(row, article)
                report.update(content_id=str(row["id"]), version=row["version"], new_versions=added)
        with _phase(report, "verify"):
            pending, missing = store.pending_jobs(jobs, args.verify_files)
            report.update(reused=len(jobs) - len(pending), missing=missing)
        with _phase(report, "raw"):
            _archive([j for j in pending if j.snapshot is not None], args, report)
            report["has_html"] |= not args.media_only
        with _phase(report, "media"):
            _archive([j for j in pending if j.snapshot is None], args, report)
        with _phase(report, "cover"):
            report["repeated_in_body"] = mark_repeated_cover(row["id"], row["version"])
        report["phase"] = "done"
    except FAILURES as error:
        report["error"] = _code(error)
    finally:
        report["ms"]["total"] = round((time.perf_counter() - started) * 1000, 2)
        if args.apply and report.get("source") != "checkpoint":
            try:
                store.record(row, report)
            except FAILURES as error:
                report["record_error"] = _code(error)
                report.setdefault("error", "diagnostic_not_saved")
    return report


def options(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse a bounded, explicit selection. Invalid combinations exit before any I/O."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--content-id", action="append", type=UUID, default=[])
    parser.add_argument("--account")
    parser.add_argument("--from-date", type=date.fromisoformat)
    parser.add_argument("--to-date", type=date.fromisoformat)
    parser.add_argument("--after-id", type=UUID)
    parser.add_argument(
        "--failures",
        action="store_true",
        help="Only articles with recorded failures or pending objects",
    )
    parser.add_argument(
        "--pending-verification",
        action="store_true",
        help="Select verification errors and interrupted waits only. With --inspect or --apply enable the visible browser",
    )
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument(
        "--url", help="Known first-party URL with --source-id. No discovery or follow operations."
    )
    parser.add_argument("--source-id", type=UUID)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--refresh", action="store_true", help="Explicitly request a fresh document")
    mode.add_argument(
        "--reparse", action="store_true", help="Require saved HTML. Never request an article URL."
    )
    mode.add_argument(
        "--media-only", action="store_true", help="Only repair the current attachment manifest"
    )
    mode.add_argument(
        "--html-file",
        type=Path,
        help="UTF-8 first-party response after manual verification for one ID",
    )
    parser.add_argument(
        "--verify-files",
        action="store_true",
        help="Check physical objects, restore missing bytes by hash",
    )
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    parser.add_argument("--attempts", type=int, choices=range(1, 5), default=2)
    parser.add_argument(
        "--verify-in-browser",
        action="store_true",
        help="On a verification page, pause in a fresh visible browser and resume after operator verification",
    )
    parser.add_argument(
        "--verification-timeout",
        type=int,
        default=600,
        help="Seconds to wait for the operator (15–3600)",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--inspect", action="store_true", help="Read/parse and verify without writing"
    )
    action.add_argument("--apply", action="store_true", help="Write only the selected items")
    args = parser.parse_args(argv)
    if args.pending_verification and (args.inspect or args.apply):
        args.verify_in_browser = True
    if not 15 <= args.verification_timeout <= 3600:
        parser.error("Choose a verification timeout of 15–3600 seconds")
    if args.verify_in_browser and (
        args.html_file or args.media_only or args.reparse or not (args.apply or args.inspect)
    ):
        parser.error("Browser verification requires --inspect or --apply with a possible HTTP read")
    scope = any(
        (
            args.content_id,
            args.account,
            args.from_date,
            args.to_date,
            args.failures,
            args.pending_verification,
        )
    )
    if not 1 <= args.limit <= 100 or len(args.content_id) > args.limit:
        parser.error("Choose a limit of 1–100 covering all requested IDs")
    if not (scope or args.url) or bool(args.url) != bool(args.source_id):
        parser.error("Select IDs, account, dates, failures, or a URL and source ID")
    if args.url and (scope or args.after_id or args.reparse or args.media_only):
        parser.error("Use a single URL without other selectors")
    if args.html_file and not (len(args.content_id) == 1 or args.url):
        parser.error("A local file requires exactly one ID or URL")
    if args.from_date and args.to_date and args.from_date > args.to_date:
        parser.error("Expected an ordered date interval")
    return args


def main(argv: list[str] | None = None) -> int:
    """Emit one JSON receipt per article. Return nonzero on unresolved or incomplete selections."""
    args = options(argv)
    ids = [str(i) for i in args.content_id]
    try:
        rows = (
            [store.url_target(str(args.source_id), args.url)]
            if args.url
            else store.targets(
                ids,
                args.account,
                args.from_date,
                args.to_date,
                args.limit,
                str(args.after_id) if args.after_id else None,
                args.failures and not args.pending_verification,
                args.pending_verification and not ids,
            )
        )
        if ids and {str(r["id"]) for r in rows} != set(ids):
            raise ValueError("empty_or_ineligible_selection")
        if args.pending_verification and ids:
            # Validate the full request before filtering so an ineligible ID
            # cannot be silently skipped, but a completed ID can be resumed past.
            rows = [r for r in rows if r["verification_pending"]]
        if not rows:
            if args.pending_verification:
                print(json.dumps(dict(phase="no_pending_verification", count=0)))
                return 0
            raise ValueError("empty_or_ineligible_selection")
    except FAILURES as error:
        print(json.dumps(dict(phase="selection", error=_code(error))))
        return 2
    failed = False
    args.browser = ArticleBrowser() if args.verify_in_browser else None
    try:
        for index, row in enumerate(rows):
            result = process(row, args)
            paused = result.get("phase") == "verification" and result.get("error")
            if paused:
                result["remaining"] = len(rows) - index - 1
            print(json.dumps(result, ensure_ascii=True), flush=True)
            failed |= bool(result.get("error"))
            if paused:
                break
    finally:
        if args.browser:
            args.browser.close()
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
