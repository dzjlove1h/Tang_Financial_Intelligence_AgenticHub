"""Run due platform collectors from the local host and report every attempt to PostgreSQL."""

import argparse
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

if __package__:
    from .collector_timing import NS_PER_MS, TIMING_ENV, WECHAT_STAGES, stage_durations_ms
    from .wechat_runtime import V1_PYTHON_ENV, WechatRuntime, v1_python
else:
    from collector_timing import NS_PER_MS, TIMING_ENV, WECHAT_STAGES, stage_durations_ms
    from wechat_runtime import V1_PYTHON_ENV, WechatRuntime, v1_python

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ("x", "wechat", "douyin", "xiaohongshu")
PERMANENT = {
    "rate_limited",
    "cross_origin_redirect",
    "verification_required",
    "latest_unconfirmed",
    "publication_time_missing",
    "withdrawn_note",
    "x_lease_cancelled",
    "platform_error",
    "access_denied",
    "account_not_configured",
    "active_followed_source_does_not_match",
    "ambiguous_source",
    "author_identity_unverified",
    "author_mismatch",
    "login_required",
    "browser_reader_not_configured",
    "session_busy",
    "browser_unavailable",
    "x_latest_mismatch",
    "video_unavailable",
    "unsupported_host",
    "wechat_body_and_raw_storage_policies_required",
    "weixinmp_login_required",
    "weixinmp_package_missing",
    "weixinmp_package_outdated",
    "weixinmp_background_unavailable",
    "weixinmp_foreground_detected",
    "weixinmp_window_changed",
    "weixinmp_monitor_failed",
    "weixinmp_autofocus_enabled",
    "weixinmp_profile_not_rendered",
    "weixinmp_profile_cache_unavailable",
    "weixinmp_profile_cache_stale",
    "weixinmp_article_identity_mismatch",
    "weixinmp_latest_unconfirmed",
    "weixinmp_article_link_not_exposed",
    "weixinmp_verification_required",
    "weixinmp_search_limited",
    "weixinmp_redirect",
    "weixinmp_http_error",
    "weixinmp_title_mismatch",
    "weixinmp_version_unsupported",
    "weixinmp_account_ambiguous",
    "weixinmp_account_not_found",
    "douyin_source_profile_required",
}
log = logging.getLogger(__name__)


def run_command(
    args: list[str], timeout_seconds: int, *, workspace: WechatRuntime | None = None
) -> subprocess.CompletedProcess:
    """Apply a bound to the process tree that owns this lease."""
    env = {**os.environ, TIMING_ENV: "1"}
    env.pop(V1_PYTHON_ENV, None)
    if workspace is not None:
        started = time.monotonic()
        if "weixinmp_v1" in args and "--no-mouse" in args and (python := v1_python()):
            env[V1_PYTHON_ENV] = python
        identifier = workspace.acquire(timeout_seconds)
        log.info("WeChat workspace ready in %d ms", (time.monotonic() - started) * 1000)
        remaining = timeout_seconds - (time.monotonic() - started)
        if remaining <= 0:
            raise subprocess.TimeoutExpired("wechat_workspace", timeout_seconds)
        timeout_seconds = remaining
        args = [*args, "--worker-container", identifier]
    with subprocess.Popen(
        args,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=os.name != "nt",
        env=env,
    ) as process:
        try:
            out, err = process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired as error:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    check=False,
                )
            else:
                os.killpg(process.pid, signal.SIGKILL)
            process.kill()
            _, error.stderr = process.communicate()
            raise
        return subprocess.CompletedProcess(args, process.returncode, out, err)


def read_report(out: bytes) -> dict:
    """Read only the final structured record from a collector's output."""
    try:
        record = json.loads(out.splitlines()[-1])
    except (IndexError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def failure(stage: str, reason: object, external_id: object = None) -> dict:
    """Keep diagnostic codes and stable content IDs. Script output may contain credentials."""
    code = reason if re.fullmatch(r"[a-zA-Z0-9_]{1,64}", str(reason or "")) else "collector_error"
    result = {"stage": stage, "reason": code, "retryable": code not in PERMANENT}
    if re.fullmatch(r"[a-zA-Z0-9_]{1,64}", str(external_id or "")):
        result["external_id"] = str(external_id)
    return result


def command_for(job: dict, output: Path, container_name: str) -> list[str]:
    """Map a known platform and source UUID to an existing local collector."""
    source = job["source_id"]
    platform = job["platform"]
    if platform == "wechat":
        if job.get("follow_flow"):
            return [
                sys.executable,
                "-m",
                "scripts.collect_weixinmp",
                "--source-id",
                source,
                "--profile-only",
                "--collector-type",
                job.get("collector_type") or "weixinmp_v1",
                *(
                    ["--refresh-after-ms", str(job["refresh_after_ms"])]
                    if job.get("refresh_after_ms")
                    else []
                ),
            ]
        collector_type = job.get("collector_type") or "weixinmp_v1"
        # DP_WEIXINMP_INPUT=mouse lets the attended v1 collector bring WeChat forward and use
        # the real mouse; its no-mouse path cannot lay out pages left in the background.
        mouse = collector_type == "weixinmp_v1" and os.environ.get("DP_WEIXINMP_INPUT") == "mouse"
        return [
            sys.executable,
            "-m",
            "scripts.collect_weixinmp",
            "--source-id",
            source,
            "--run-weixinmp",
            *([] if mouse else ["--no-mouse"]),
            "--collector-type",
            collector_type,
        ]
    if platform == "douyin":
        return [
            sys.executable,
            "-m",
            "scripts.collect_douyin_history",
            "--source-id",
            source,
            "--output",
            str(output),
            "--max-pages",
            "1",
            "--max-posts",
            "1",
            *(["--local-session"] if job.get("browser_member") else []),
            *(
                ["--specified", job["requested_work"]]
                if job.get("requested_work")
                else ["--latest-one"]
            ),
        ]
    compose = [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--name",
        container_name,
        "-e",
        TIMING_ENV,
        "-v",
        f"{ROOT}:/workspace:ro",
        "-w",
        "/workspace",
    ]
    if platform == "xiaohongshu":
        if job.get("browser_member"):
            return [
                sys.executable,
                "-m",
                "scripts.xiaohongshu_session",
                "--source-id",
                source,
                "--member",
                job["browser_member"],
                "--author",
                job.get("external_account_id") or "",
            ]
        return [
            *compose,
            "-e",
            "DP_XHS_COOKIE",
            "collector-store",
            "python",
            "-m",
            "scripts.persist_xiaohongshu_history",
            "--account",
            job["name"],
            "--source-id",
            source,
            *(["--latest-one"] if job.get("follow_flow") or job.get("batch_id") else []),
        ]
    ca = Path(os.environ.get("DP_X_CA_FILE") or ROOT / ".local/x-ca.pem")
    if ca.is_file():
        compose.extend(
            ["-v", f"{ca.resolve()}:/tmp/x-ca.pem:ro", "-e", "DP_X_CA_FILE=/tmp/x-ca.pem"]
        )
    elif os.environ.get("DP_X_CA_FILE"):
        raise ValueError("x_ca_file_missing")
    if job.get("id") and job.get("attempt"):
        compose.extend(["-e", f"DP_COLLECTOR_LEASE={job['id']}/{job['attempt']}"])
    return [
        *compose,
        "-e",
        "DEEPSEEK_API_KEY=",
        "-e",
        "DP_X_COOKIE=" if job.get("browser_member") else "DP_X_COOKIE",
        "-v",
        f"{output}:/history",
        "collector-store",
        "python",
        "-m",
        "scripts.collect_x_incremental",
        source,
        "--output",
        "/history",
    ]


def douyin_errors(output: Path, result: subprocess.CompletedProcess) -> list[dict]:
    path = output / "summary-selected.json"
    if not path.exists():
        if reason := re.fullmatch(rb"session_error:([a-z_]{1,60})", result.stderr.strip()):
            return [failure("discovery", reason[1].decode())]
        if b"creator needs an active Douyin follow" in result.stderr:
            return [failure("discovery", "douyin_source_profile_required")]
        return [failure("launch", "douyin_report_missing")]
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not rows:
        return [failure("discovery", "douyin_source_profile_required")]
    row = rows[0]
    index = row["indexes"]["douyin_profile"]["result"]
    errors = []
    if index not in ("list_end_reported", "page_limit", "more", "specified"):
        errors.append(failure("discovery", index))
    if row["failed_last_read"]:
        state = json.loads((output / row["file"]).read_text(encoding="utf-8"))
        errors.extend(
            failure("detail", info["result"], native_id)
            for native_id, info in state["candidates"].items()
            if info.get("result") not in (None, "verified")
        )
    archive = output / "archive-selected.json"
    if archive.exists():
        for receipts in json.loads(archive.read_text(encoding="utf-8")).values():
            for item in receipts:
                for obj in item["objects"]:
                    if obj["status"] != "ready":
                        errors.append(
                            failure("archive", obj.get("reason") or obj["status"], item["post_id"])
                        )
                if item["media_missing"]:
                    errors.append(failure("archive", "douyin_media_missing", item["post_id"]))
    return errors


def get_errors(platform: str, result: subprocess.CompletedProcess, output: Path) -> list[dict]:
    if platform == "douyin":
        return douyin_errors(output, result)
    report = read_report(result.stdout)
    if platform == "x":
        if not isinstance(report.get("errors"), list):
            return [failure("worker", "collector_result_unavailable")]
        return [
            failure(item["stage"], item["reason"], item.get("external_id"))
            | {"retryable": item.get("retryable", True)}
            for item in report.get("errors", [])
        ]
    if platform == "wechat":
        if report.get("error"):
            stage = "launch" if report["error"] == "weixinmp_package_missing" else "discovery"
            return [failure(stage, report["error"])]
        if not report:
            return [failure("worker", "collector_result_unavailable")]
        errors = []
        if report.get("detail_error") and not report.get("body_available"):
            errors.append(failure("detail", report["detail_error"], report.get("article_id")))
        if report.get("failures"):
            errors.append(failure("archive", "wechat_archive_failed", report.get("article_id")))
        return errors
    if report.get("reason"):
        return [failure("discovery", report["reason"])]
    return [
        failure(
            "archive" if "role" in item else "detail" if "note_id" in item else "discovery",
            item.get("state") or item.get("status"),
            item.get("note_id"),
        )
        for item in (report.get("failures") or [])
    ]


def wechat_quality(report: dict) -> dict | None:
    """Return bounded observations from an ingestion report, never raw article data."""
    desktop = {"desktop": report["desktop"]} if report.get("desktop") else {}
    if report.get("error") or "body_chars" not in report:
        return desktop or None
    counts = {
        key: report[key]
        for key in ("export_body_chars", "body_chars", "image_references", "media_references")
    }
    counts["images_ready"] = report["ready"].get("image", 0)
    if any(type(value) is not int or value < 0 for value in counts.values()):
        raise ValueError("invalid_wechat_measurements")
    if report["media_status"] not in ("extracted", "detail_unavailable", "not_provided"):
        raise ValueError("invalid_wechat_media_status")
    error = report.get("detail_error")
    return {
        **desktop,
        **counts,
        "body_available": counts["body_chars"] > 0,
        "media_status": report["media_status"],
        "detail_error": failure("detail", error)["reason"] if error else None,
    }


def execute(
    job: dict, root: Path, *, workspace: WechatRuntime | None = None
) -> tuple[list[dict], dict[str, int], dict | None]:
    """Return code-based diagnostics, measured stage durations and optional article quality."""
    output = root / job["source_id"]
    platform = job["platform"]
    if platform == "douyin":
        # A job UUID is globally unique. Avoid nesting two UUIDs before a long sec_uid on Windows.
        output = root / f"dy-{job['id']}-{job['attempt']}"
    name = f"dp-collect-{job['id']}-{job['attempt']}"
    stderr = b""
    quality = None
    try:
        output.mkdir(parents=True, exist_ok=True)
        if job.get("browser_member") == "disabled":
            return [failure("launch", "browser_reader_not_configured")], {}, None
        if (
            platform in ("x", "douyin")
            and job.get("browser_member")
            and (
                job["browser_member"] != os.getenv("DP_BROWSER_LOOKUP_MEMBER")
                or not job.get("follow_flow")
            )
        ):
            return [failure("launch", "browser_reader_not_configured")], {}, None
        if platform == "wechat" and sys.platform != "win32":
            return [failure("launch", "unsupported_host")], {}, None
        command = command_for(job, output, name)
        if platform == "x" and job.get("browser_member"):
            try:
                from scripts.platform_session import SessionError
                from scripts.x_session import visible_latest
            except ImportError:
                return [failure("launch", "browser_unavailable")], {}, None
            try:
                key = visible_latest(job["browser_member"], job["handle"])
            except SessionError as exc:
                return [failure("discovery", str(exc))], {}, None
            command.extend(["--visible-latest", key])
        if platform == "wechat" and workspace is not None:
            result = run_command(command, job["timeout_seconds"], workspace=workspace)
        else:
            result = run_command(command, job["timeout_seconds"])
        stderr = result.stderr
        errors = get_errors(platform, result, output)
        if job.get("follow_flow"):
            for error in errors:
                if error["reason"] == "x_http_429":
                    error["retryable"] = False
        if platform == "wechat":
            report = read_report(result.stdout)
            if workspace is not None:
                transport_errors = {"pipeline_process_failed", "TimeoutExpired", "OSError"}
                workspace.release(discard=not report or report.get("error") in transport_errors)
            quality = wechat_quality(report)
            if not errors and (not quality or "body_chars" not in quality):
                errors = [failure("worker", "collector_result_unavailable")]
        if not errors and not result.returncode:
            report = read_report(result.stdout)
            key = report.get(
                {"x": "external_id", "wechat": "article_id", "xiaohongshu": "latest_note_id"}.get(
                    platform
                )
            )
            changed = report.get("inserted" if platform == "x" else "new_versions")
            if platform == "douyin":
                path = output / "archive-selected.json"
                archive = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
                records = [
                    r
                    for group in archive.values()
                    for r in group
                    if r["source_id"] == job["source_id"]
                ]
                if len(records) == 1:
                    key, changed = records[0]["post_id"], records[0]["changed"]
            if key and changed is not None:
                quality = {
                    **(quality or {}),
                    "external_content_id": str(key),
                    "result": "stored" if changed else "unchanged",
                }
            elif job.get("batch_id") or job.get("follow_flow") or platform == "douyin":
                errors = [failure("worker", "collector_result_unavailable")]
        if result.returncode and not errors:
            errors = [failure("launch", f"collector_exit_{abs(result.returncode)}")]
    except subprocess.TimeoutExpired as error:
        stderr = error.stderr or b""
        if platform == "wechat" and workspace is not None:
            workspace.close()
        if platform in ("x", "xiaohongshu"):
            try:
                subprocess.run(
                    ["docker", "rm", "-f", name], capture_output=True, timeout=15, check=False
                )
            except (OSError, subprocess.SubprocessError):
                log.warning("Collector container cleanup deferred for job %s", job["id"])
        errors = [failure("worker", "collector_timeout")]
    except subprocess.CalledProcessError:
        errors = [failure("launch", "collector_runtime_unavailable")]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        errors = [failure("worker", "collector_result_unavailable")]
    if platform == "wechat" and (timings := stage_durations_ms(stderr, stages=WECHAT_STAGES)):
        log.info("WeChat job %s local stages (ms) %s", job["id"], timings)
    return errors, stage_durations_ms(stderr), quality


def queue(command: str, args: list[str], data: dict | None = None) -> dict | None:
    # Older workers ignore collector_type and would launch v1 on a v2 lease.
    if command == "claim" and (not args or "wechat" in args):
        args = [*args, "--supports-weixinmp-v2"]
    process = subprocess.run(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "api",
            "python",
            "-m",
            "app.collector_queue",
            command,
            *args,
        ],
        cwd=ROOT,
        input=json.dumps(data).encode() if data else b"",
        capture_output=True,
        timeout=30,
        check=True,
    )
    return json.loads(process.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=PLATFORMS, action="append")
    parser.add_argument("--once", action="store_true", help="claim at most one task")
    parser.add_argument("--wechat-mode", choices=("full", "links"), default="full")
    parser.add_argument(
        "--job-id", action="append", help="Limit link processing to these manual jobs"
    )
    parser.add_argument("--output", type=Path, default=ROOT / ".local/collectors")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.wechat_mode == "links":
        if args.platform != ["wechat"] or sys.platform != "win32":
            parser.error("Link mode requires --platform wechat on the Windows host")
        if not __package__:
            sys.path.insert(0, str(ROOT))
        from scripts.run_wechat_links import run

        run(args.job_id, once=args.once)
        return
    if args.job_id:
        parser.error("--job-id requires --wechat-mode links")
    filters = [item for platform in args.platform or PLATFORMS for item in ("--platform", platform)]
    workspace = WechatRuntime()
    try:
        _work_loop(args, filters, workspace)
    finally:
        workspace.close()


def _work_loop(args: argparse.Namespace, filters: list[str], workspace: WechatRuntime) -> None:
    pending = None
    idle_delay = 1 if args.platform == ["wechat"] else 5
    while True:
        workspace.expire_idle()
        try:
            if pending is None:
                requested = time.perf_counter_ns()
                job = queue("claim", filters)
                if job:
                    started = time.perf_counter_ns()
                    if job["platform"] == "wechat":
                        log.info(
                            "WeChat job %s claimed in %d ms",
                            job["id"],
                            (started - requested) // NS_PER_MS,
                        )
                        errors, durations, quality = execute(
                            job, args.output.resolve(), workspace=workspace
                        )
                    else:
                        errors, durations, quality = execute(job, args.output.resolve())
                    pending = {
                        "job_id": job["id"],
                        "attempt": job["attempt"],
                        "errors": errors,
                        "execution_ms": (time.perf_counter_ns() - started) // NS_PER_MS,
                        "stage_durations_ms": durations,
                        "collector_type": job.get("collector_type"),
                        "quality": quality,
                    }
            if pending:
                reporting = time.perf_counter_ns()
                try:
                    saved = queue("complete", [], pending)
                except subprocess.TimeoutExpired:
                    # Completion is idempotent for this job/attempt. Never replay a manual read.
                    if not args.once:
                        raise
                    saved = queue("complete", [], pending)
                log.info(
                    "Collection job %s attempt %s: %s (report took %d ms)",
                    pending["job_id"],
                    pending["attempt"],
                    saved["status"] if saved else "lease replaced",
                    (time.perf_counter_ns() - reporting) // NS_PER_MS,
                )
                pending = None
                if not args.once and job["platform"] == "wechat":
                    # Only the server may choose the next eligible source or release a retry.
                    idle_delay = 1
                    continue
                idle_delay = 5
            if args.once:
                return
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            log.error("Collector queue unavailable: %s", type(error).__name__)
            if args.once:
                raise SystemExit(1) from None
            idle_delay = 5
        time.sleep(idle_delay)
        idle_delay = min(5, idle_delay * 2)


if __name__ == "__main__":
    main()
