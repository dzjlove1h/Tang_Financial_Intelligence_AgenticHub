"""Collect one public article link for each of the 57 configured WeChat accounts."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID

from scripts.collect_weixinmp import ROOT, _latest, _pipeline
from scripts.weixinmp_adapter import MAX_BYTES, observation
from scripts.x_public_io import write_json

DESKTOP_ERRORS = {
    "weixinmp_window_obstructed",
    "weixinmp_window_not_foreground",
    "weixinmp_login_required",
    "weixinmp_busy",
}
SKIP_DISCOVERY_RETRY = DESKTOP_ERRORS | {
    "weixinmp_account_not_found",
    "weixinmp_account_ambiguous",
    "collector_output_too_large",
}


def followed_accounts() -> dict[str, str]:
    """Return the maintained source names and their exact WeChat search names in order."""
    doc = json.loads((ROOT / "docs" / "初始关注文档.json").read_text(encoding="utf-8"))
    return {
        item["公众号名称"]: item.get("采集名称", item["公众号名称"])
        for item in doc["平台"]["微信公众号"]["账号"]
    }


def run(
    folder: Path,
    *,
    replay: bool,
    discover_only: bool,
    retry_failed: bool = False,
    attempts: int = 2,
    no_mouse: bool = False,
) -> int:
    """Checkpoint each account, retry transient discovery errors and return the batch status."""
    if not 1 <= attempts <= 5:
        raise ValueError("Discovery attempts must be between 1 and 5")
    report_path = folder / ("imports.json" if replay else "collection.json")
    if retry_failed and not report_path.is_file():
        raise ValueError("Retry needs an existing collection.json")
    report = json.loads(report_path.read_bytes()) if report_path.exists() else {}
    search_names = followed_accounts()
    accounts = list(search_names)
    if retry_failed:
        accounts = [name for name in accounts if report.get(name, {}).get("status") == "failed"]
        if not accounts:
            return 0
    folder.mkdir(parents=True, exist_ok=True)
    sources = {} if discover_only else _pipeline("followed", None, None)
    for account in accounts:
        resume_status = report.get(account, {}).get("status")
        if not replay and resume_status not in {None, "failed", "discovered"}:
            continue
        key = hashlib.sha256(account.encode()).hexdigest()[:24]
        path = folder / f"{key}.json"
        result = {"account": account}
        search_name = search_names[account]
        if search_name != account:
            result["searched_name"] = search_name
        try:
            if path.exists():
                payload = json.loads(path.read_bytes())
            elif replay:
                continue
            else:
                payload = _discover(search_name, result, attempts, no_mouse=no_mouse)
                if search_name != account:
                    if not isinstance(payload, dict) or payload.get("account") != search_name:
                        raise ValueError("account_mismatch")
                    payload = {**payload, "account": account}
            article = observation(payload, account, None)
            result["article_url"] = article["article_url"]
            if not path.exists():
                checkpoint = {
                    "account": account,
                    "accountId": article["collector_account_id"],
                    "url": article["article_url"],
                    "title": article["title"],
                    "publishedAt": payload["publishedAt"],
                }
                write_json(path, checkpoint)
            if discover_only:
                result["status"] = "discovered"
            elif len({account, search_name}.intersection(sources)) != 1:
                result["status"] = "source_unmapped_or_ambiguous"
            else:
                # Checkpoints keep the list label. Formal sources use the exact search
                # name, while pre-correction sources may still use the label.
                configured = search_name if search_name in sources else account
                data = json.dumps({**payload, "account": configured}, ensure_ascii=False).encode()
                if len(data) > MAX_BYTES:
                    raise ValueError("collector_output_too_large")
                article_result = _pipeline(
                    "ingest",
                    UUID(sources[configured]),
                    None,
                    data,
                )
                result.update(article_result)
                result["failures"] = len(result["failures"])
                if result["failures"]:
                    result["status"] = "archive_incomplete"
                elif result["detail_error"]:
                    result["status"] = "detail_pending"
                else:
                    result["status"] = "stored"
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as error:
            result["status"] = "failed"
            result["error"] = (
                str(error) if isinstance(error, RuntimeError) else type(error).__name__
            )
        report[account] = result
        _save_report(report_path, report)
        print(json.dumps(result, ensure_ascii=True), flush=True)
        if result.get("error") in DESKTOP_ERRORS:
            return 1
    return int(
        any(
            report[account]["status"] not in {"stored", "discovered"}
            for account in accounts
            if account in report
        )
    )


def _discover(account: str, result: dict, attempts: int, *, no_mouse: bool = False) -> dict:
    """Return the collector export, retrying eligible failures with a short delay."""
    for attempt in range(1, attempts + 1):
        result["discovery_attempts"] = attempt
        try:
            return json.loads(_latest(account, "", no_mouse=no_mouse))
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            if attempt == attempts or str(error) in SKIP_DISCOVERY_RETRY:
                raise
            time.sleep(2 ** (attempt - 1))


def _save_report(path: Path, report: dict) -> None:
    # A Windows reader can temporarily prevent replacement of the current report.
    for delay in (0.1, 0.25, 0.5):
        try:
            write_json(path, report)
            return
        except PermissionError:
            time.sleep(delay)
    write_json(path, report)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", action="store_true")
    mode.add_argument("--discover-only", action="store_true")
    mode.add_argument("--retry-failed", action="store_true", help="Run only failed report entries")
    parser.add_argument("--attempts", type=int, choices=range(1, 6), default=2)
    parser.add_argument(
        "--no-mouse", action="store_true", help="Do not use global mouse or keyboard input"
    )
    args = parser.parse_args()
    if not args.replay and sys.platform != "win32":
        parser.error("Discovery requires an interactive Windows session")
    if args.retry_failed and not (args.checkpoint / "collection.json").is_file():
        parser.error("--retry-failed requires an existing collection.json")
    return run(
        args.checkpoint,
        replay=args.replay,
        discover_only=args.discover_only,
        retry_failed=args.retry_failed,
        attempts=args.attempts,
        no_mouse=args.no_mouse,
    )


if __name__ == "__main__":
    sys.exit(main())
