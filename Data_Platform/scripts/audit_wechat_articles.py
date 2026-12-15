"""Read-only article and object audit. No publisher, client, model or speech calls."""

import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from app import object_store
from app.db import database
from app.reading import catalog, incomplete_articles, presentation
from scripts.persist_wechat_history import media_target
from scripts.wechat_articles import article_id
from scripts.wechat_repair_store import MAX_RAW
from scripts.wechat_response import public_link, unpack_response

AUDIT_SQL = """
    SELECT c.id,c.source_id,c.version,c.platform,c.source_url,c.author_name AS account,c.status,
           to_char(c.published_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD') AS day,
           to_char(c.collected_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD') AS collected,
           v.snapshot ? 'reading_layout' AS layout, length(c.body_text) AS chars,
           v.snapshot#>>'{reading_layout,coverage}' AS coverage,
           v.snapshot#>'{reading_layout,counts}' AS picture_counts,
           CASE WHEN c.status='active' AND v.body_erased_at IS NULL
                     AND data.body_visible(c.source_id,c.id,c.version)
                THEN v.snapshot->'wechat_media' END AS manifest,
           raw.object_key,raw.sha256,raw.presentation AS hint,raw.media_type,
           ARRAY(SELECT al.article_key FROM data.wechat_article_aliases al
                 WHERE (al.source_id,al.content_id)=(c.source_id,c.id)) AS aliases,
           (v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,c.version)) AS visible
    FROM data.contents c JOIN data.content_versions v ON (v.content_id,v.version)=(c.id,c.version)
    LEFT JOIN LATERAL (
        SELECT o.object_key,o.sha256,o.presentation,o.media_type
        FROM data.content_objects o JOIN data.retention_policies p
          ON p.source_id=c.source_id AND p.kind='raw' AND p.storage_allowed
        WHERE (o.content_id,o.version)=(c.id,c.version) AND o.kind='raw'
          AND (o.object_key=c.raw_object_key OR o.presentation->>'has_html'='true')
          AND o.status='ready' AND (o.expires_at IS NULL OR o.expires_at>now())
        ORDER BY (o.presentation->>'has_html'='true') DESC NULLS LAST,o.created_at DESC LIMIT 1
    ) raw ON true
    WHERE c.platform='wechat' ORDER BY c.id
"""


def _snapshot(row: dict) -> tuple[bool, str, str]:
    if not row["object_key"] or not row["visible"] or row["status"] != "active":
        return False, "", "unavailable"
    try:
        obj = object_store.client().get_object(Bucket=object_store.BUCKET, Key=row["object_key"])
        with closing(obj["Body"]) as body:
            raw = body.read(MAX_RAW + 1)
        if len(raw) > MAX_RAW or hashlib.sha256(raw).hexdigest() != row["sha256"]:
            return False, "", "checksum_error"
        if row["media_type"] != "application/json":
            return False, "", "unknown_format"
        doc = json.loads(raw)
        if doc["article_id"] != article_id(row["source_url"] or ""):
            return False, "", "identity_mismatch"
        issue = ""
        for obs in doc["observations"].values():
            if obs.get("web_response"):
                unpack_response(obs["web_response"], row["source_url"], aliases=row["aliases"])
                return True, "", "verified"
            if obs.get("detail_error"):
                issue = obs["detail_error"]
        return False, issue, "legacy"
    except (
        OSError,
        BotoCoreError,
        ClientError,
        KeyError,
        AttributeError,
        ValueError,
        TypeError,
    ) as exc:
        return False, "", type(exc).__name__


def _head(item: dict) -> tuple[tuple, str]:
    status = "ok"
    try:
        head = object_store.client().head_object(Bucket=object_store.BUCKET, Key=item["object_key"])
        if not head["ContentLength"] or head["Metadata"].get("sha256") != item["sha256"]:
            status = "mismatch"
    except ClientError as exc:
        status = (
            "missing" if exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404 else "unknown"
        )
    except (OSError, BotoCoreError):
        status = "unknown"
    return (item["content_id"], item["version"]), status


def _association_errors(row: dict, media: list[dict], file_keys: dict) -> int:
    """Compare the retained manifest with the visible catalog, including reference-only items."""
    if row["manifest"] is None:
        return 0
    prefix = f"wechat/{row['source_id']}/{row['id']}/v{row['version']}"
    try:
        expected = dict(media_target(prefix, asset) for asset in row["manifest"])
    except (AttributeError, KeyError, ValueError, TypeError):
        return 1
    visible = {str(item["id"]) for item in media}
    mismatches = visible ^ expected.keys()
    for oid in visible & expected.keys():
        if oid in file_keys and file_keys[oid] != expected[oid]:
            mismatches.add(oid)
    return len(mismatches)


def scan(*, inspect_raw: bool, verify_files: bool, workers: int) -> list[dict]:
    """Inspect one consistent database snapshot and optionally check its retained RustFS objects."""
    with database() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur.execute(AUDIT_SQL)
        rows = cur.fetchall()
        assets = catalog(cur, rows)
        incomplete = incomplete_articles(cur, rows)
        objects = []
        if verify_files:
            cur.execute("""SELECT o.id,o.content_id,o.version,o.object_key,o.sha256
                          FROM data.content_objects o JOIN data.contents c ON (c.id,c.version)=(o.content_id,o.version)
                          JOIN data.retention_policies p ON p.source_id=c.source_id AND p.kind=o.kind AND p.storage_allowed
                          WHERE c.platform='wechat' AND c.status='active' AND o.status='ready'
                            AND o.kind IN ('image','video') AND (o.expires_at IS NULL OR o.expires_at>now())""")
            objects = cur.fetchall()
    file_keys = {str(obj["id"]): obj["object_key"] for obj in objects}
    files = defaultdict(list)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        raw_data = list(pool.map(_snapshot, rows)) if inspect_raw else []
        for key, status in pool.map(_head, objects):
            files[key].append(status)
    results = []
    for i, row in enumerate(rows):
        key = (row["id"], row["version"])
        media = assets[key]
        api = presentation(
            "wechat",
            (row["chars"] or 0) if row["visible"] else 0,
            media,
            incomplete=key in incomplete,
        )
        cover = api["cover"]
        hint = row["hint"] or {}
        counts = (row["picture_counts"] or {}) if row["visible"] else {}
        url = row["source_url"] or ""
        try:
            fetchable = bool(public_link(url))
        except ValueError:
            fetchable = False
        replay, legacy, state = (
            raw_data[i] if inspect_raw else (bool(hint.get("has_html")), "", "catalog")
        )
        processing = hint.get("processing") or {}
        issue = (
            processing.get("error")
            or processing.get("refresh_error")
            or hint.get("detail_error")
            or legacy
        )
        pending_verification = issue == "verification_required" or bool(
            issue and (hint.get("processing") or {}).get("phase") == "verification"
        )
        if issue and not re.fullmatch("[a-zA-Z0-9_]{1,80}", str(issue)):
            issue = "detail_error"
        notice = processing.get("notice")
        if notice not in {"account_moved", "publisher_deleted", "publisher_restricted"}:
            notice = "-"
        results.append(
            dict(
                id=str(row["id"]),
                version=row["version"],
                account=row["account"],
                day=row["day"] or "",
                collected=row["collected"] or "",
                official=bool(article_id(url)),
                fetchable=fetchable,
                active=row["status"] == "active",
                visible=bool(row["visible"]),
                layout=bool(row["layout"]),
                preview=row["coverage"] == "preview",
                manifest_slots=counts.get("manifest_slots"),
                dom_image_slots=counts.get("dom_image_slots", counts.get("image_slots")),
                reconstructed_slots=counts.get("reconstructed_slots", 0),
                unplaced_slots=counts.get("unplaced_slots"),
                picture_list_conflict=bool(
                    counts.get("picture_list_invalid") or counts.get("picture_prefix_mismatch")
                ),
                verification_pending=pending_verification,
                refresh_failed=bool(processing.get("refresh_error")),
                notice=notice,
                cover=cover.source if cover else "-",
                images=api["image_count"],
                videos=api["video_count"],
                ready=api["ready_media_count"],
                decorations=sum(
                    (a["presentation"] or {}).get("role") == "decoration" for a in media
                ),
                body_ready=sum(
                    a["kind"] == "image"
                    and (a["presentation"] or {}).get("role", "image") == "image"
                    and a["status"] == "ready"
                    and not (a["presentation"] or {}).get("file_missing", False)
                    for a in media
                ),
                status=api["content_status"],
                html=replay,
                raw=state,
                error=issue or "-",
                pending=sum(a["status"] == "pending" for a in media),
                retry=sum(
                    (a["status"] == "reference" and a["stored"])
                    or bool((a["presentation"] or {}).get("file_missing"))
                    for a in media
                ),
                ref_only=sum(a["status"] == "reference" and not a["stored"] for a in media),
                image_refs=sum(
                    a["status"] == "reference"
                    and not a["stored"]
                    and a["kind"] == "image"
                    and (a["presentation"] or {}).get("role", "image") == "image"
                    for a in media
                ),
                manifest_items=len(row["manifest"] or [])
                if isinstance(row["manifest"], list)
                else 0,
                association_errors=_association_errors(row, media, file_keys),
                checked_files=len(files[key]),
                file_errors=sum(s in {"missing", "mismatch"} for s in files[key]),
                unknown_files=files[key].count("unknown"),
            )
        )
    return results


def metrics(rows: list[dict]) -> dict:
    """Count articles, not objects. A retained reference is not a successful download."""
    flags = {
        "原封面标记": lambda r: r["cover"] == "original",
        "分享封面": lambda r: r["cover"] == "share",
        "降级封面": lambda r: r["cover"] in {"inline", "video_poster", "archive"},
        "无封面": lambda r: r["cover"] == "-",
        "有正文图引用": lambda r: r["images"] > 0,
        "无正文图引用": lambda r: not r["images"],
        "有就绪正文图": lambda r: r["body_ready"] > 0,
        "无就绪正文图": lambda r: not r["body_ready"],
        "有HTML": lambda r: r["html"],
        "原文仅预览": lambda r: r["preview"],
        "回源失败保留原版": lambda r: r.get("refresh_failed", False),
        "账号迁移提示": lambda r: r.get("notice") == "account_moved",
        "已删除提示": lambda r: r.get("notice") == "publisher_deleted",
        "内容受限提示": lambda r: r.get("notice") == "publisher_restricted",
        "有归档模板装饰": lambda r: r["decorations"] > 0,
        "可重解析": lambda r: r["html"] and r["visible"] and r["active"],
        "需再取网页": lambda r: not r["html"] and r["fetchable"] and r["visible"] and r["active"],
        "已知处理失败": lambda r: r["error"] != "-" or r["retry"] or r["file_errors"],
        "下载或文件异常": lambda r: r["retry"] or r["file_errors"],
        "媒体待处理": lambda r: r["pending"] > 0,
        "含仅引用对象": lambda r: r["ref_only"] > 0,
        "原文排版": lambda r: r["layout"] and not r["reconstructed_slots"],
        "按清单还原位置": lambda r: r["reconstructed_slots"] > 0,
        "有未定位图片": lambda r: bool(r["unplaced_slots"]),
        "图片清单待核实": lambda r: r["picture_list_conflict"],
        "验证页": lambda r: r["verification_pending"],
        "文件待核实": lambda r: r["unknown_files"] > 0,
        "正文图全部仅引用": lambda r: r["image_refs"] > 0 and r["image_refs"] == r["images"],
        "清单与可见对象不符": lambda r: r["association_errors"] > 0,
    }
    result = {"文章数": len(rows)}
    for label, match in flags.items():
        count = sum(bool(match(r)) for r in rows)
        result[label] = count
        result[label + "占比"] = f"{count / len(rows):.2%}" if rows else ""
    return result


def _csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        table = csv.DictWriter(f, fieldnames=list(rows[0]))
        table.writeheader()
        for row in rows:
            table.writerow(
                {
                    k: "'" + v
                    if isinstance(v, str)
                    and v.lstrip().startswith(("=", "+", "-", "@"))
                    and v != "-"
                    else v
                    for k, v in row.items()
                }
            )


def export_counts(rows: list[dict], directory: Path) -> None:
    """Write redacted article diagnostics and account/day CSVs, including each denominator."""
    directory.mkdir(parents=True, exist_ok=True)
    real = [r for r in rows if r["official"]]
    _csv(directory / "articles.csv", rows)
    _csv(
        directory / "totals.csv",
        [{"范围": "全部微信记录", **metrics(rows)}, {"范围": "微信原文链接", **metrics(real)}],
    )
    for name, columns in {
        "account": ["account"],
        "published": ["day"],
        "collected": ["collected"],
        "account-published": ["account", "day"],
        "account-collected": ["account", "collected"],
    }.items():
        by = defaultdict(list)
        for row in real:
            by[tuple(row[k] or "" for k in columns)].append(row)
        _csv(
            directory / (name + ".csv"),
            [{**dict(zip(columns, k, strict=True)), **metrics(by[k])} for k in sorted(by)],
        )


def main() -> None:
    """Write audit data to the explicitly named directory. Storage problems are reported per row."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--inspect-raw",
        action="store_true",
        help="Read and hash authorized raw JSON including legacy detail errors",
    )
    parser.add_argument(
        "--verify-files", action="store_true", help="Check ready object lengths and digest metadata"
    )
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=3)
    args = parser.parse_args()
    rows = scan(inspect_raw=args.inspect_raw, verify_files=args.verify_files, workers=args.workers)
    export_counts(rows, args.output)
    print(json.dumps(metrics([r for r in rows if r["official"]]), ensure_ascii=False))


if __name__ == "__main__":
    main()
