"""Replay saved WeChat article checkpoints into PostgreSQL and RustFS."""

import argparse
import json
from pathlib import Path

from scripts.archive_wechat_media import account_lock, digest, process_media
from scripts.persist_wechat_history import enable_storage, persist
from scripts.x_public_io import ROOT, write_json


def followed_accounts() -> list[str]:
    """Read the current subscriptions using the same scope as the X collector."""
    import psycopg2

    with psycopg2.connect(connect_timeout=4) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT DISTINCT a.display_name FROM data.source_accounts a
            JOIN data.sources s ON s.account_id=a.id
            JOIN data.source_subscriptions sub ON sub.source_id=s.id
            WHERE a.platform='wechat' AND s.business_status='active' AND sub.is_following
            ORDER BY a.display_name
        """)
        return [row[0] for row in cur]


def main() -> None:
    """Replay eligible checkpoints; invalid account identities raise ValueError."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--media-only",
        action="store_true",
        required=True,
        help="replay local checkpoints; for new articles use scripts.weixinmp_batch",
    )
    parser.add_argument("--account", action="append", help="exact followed account name")
    parser.add_argument("--output", type=Path, default=ROOT / ".local/wechat-history")
    parser.add_argument(
        "--references-only", action="store_true", help="record media without downloading"
    )
    parser.add_argument("--article-id", help="limit archival to one stored article")
    parser.add_argument(
        "--retry-missing", action="store_true", help="skip objects already marked ready"
    )
    parser.add_argument(
        "--enable-storage", action="store_true", help="initialize missing local retention policies"
    )
    args = parser.parse_args()
    if args.retry_missing and (args.references_only or args.enable_storage):
        parser.error("--retry-missing requires file archival")
    accounts = followed_accounts()
    selected = set(args.account or accounts)
    if selected - set(accounts):
        parser.error("select active followed accounts")
    if args.article_id and len(selected) != 1:
        parser.error("--article-id requires one account")
    args.output.mkdir(parents=True, exist_ok=True)
    summary = []
    for name in accounts:
        if name not in selected or name not in followed_accounts():
            continue
        key = digest(name)[:24]
        path = args.output / f"{key}.json"
        with account_lock(args.output / f"{key}.lock"):
            if not path.exists():
                if args.enable_storage and args.account:
                    enable_storage(name)
                elif args.article_id:
                    parser.error("article not previously collected")
                continue
            state = json.loads(path.read_text(encoding="utf-8"))
            if state["account"] != name:
                raise ValueError("checkpoint_account_mismatch")
            if args.article_id and args.article_id not in state["articles"]:
                parser.error("article not previously collected")
            if args.enable_storage:
                enable_storage(name)
                continue
            media = process_media(args.output, state, True, args.article_id)
            result = persist(
                state, args.references_only, args.article_id, retry_missing=args.retry_missing
            )
            media["verified_files"] = sum(n for role, n in result["ready"].items() if role != "raw")
            media["unverified_files"] = sum(f["role"] != "raw" for f in result["failures"])
            if not args.article_id:
                receipts = args.output / "persistence"
                receipts.mkdir(exist_ok=True)
                write_json(receipts / path.name, result)
            summary.append(
                {"account": name, "file": path.name, "media": media, "persistence": result}
            )
            count = 1 if args.article_id else len(state["articles"])
            print(
                f"{name}: {count} articles; {result['ready']}; {len(result['failures'])} failed",
                flush=True,
            )
    if args.enable_storage:
        return
    report = "media"
    if args.article_id:
        report += "-article-" + digest(args.article_id)[:24]
    write_json(args.output / (report + ("-selected.json" if args.account else ".json")), summary)
    if any(row["persistence"]["failures"] for row in summary):
        raise SystemExit("Some objects remain unverified; see persistence.failures in the report.")


if __name__ == "__main__":
    main()
