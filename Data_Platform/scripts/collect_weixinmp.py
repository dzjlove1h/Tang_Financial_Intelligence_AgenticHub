"""Run the bundled Windows WeChat collector and transfer results into the Compose pipeline."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from scripts.collector_timing import WECHAT_STAGES, forward_timings, measure_stage
from scripts.wechat_runtime import CONTAINER_ID, V1_PYTHON_ENV, compose_command, v1_python
from scripts.weixinmp_adapter import MAX_BYTES

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tools" / "WeixinMp-Python-Windows-x64" / "WeixinMp-Python-Windows-x64"
PACKAGES = {
    "weixinmp_v1": PACKAGE,
    "weixinmp_v2": ROOT
    / "tools"
    / "WeixinMp-Python-Collector-Verify-Windows-x64"
    / "WeixinMp-Windows-x64",
}
WINDOWS_FAILURES = {
    "多个公众号": "weixinmp_account_ambiguous",
    "没有找到名称匹配": "weixinmp_account_not_found",
    "登录电脑微信": "weixinmp_login_required",
    "此脚本按电脑微信": "weixinmp_version_unsupported",
    "公众号搜索结果没有加载完成": "weixinmp_search_timeout",
    "微信控件已经离开可见区域": "weixinmp_control_not_visible",
    "微信主窗口未能恢复": "weixinmp_window_unavailable",
    "微信后台搜索控件不可用": "weixinmp_background_unavailable",
    "unrecognized arguments: --background": "weixinmp_package_outdated",
    "未能切到前台": "weixinmp_window_not_foreground",
    "没有保持在前台": "weixinmp_window_not_foreground",
    "目标控件被其他窗口遮挡": "weixinmp_window_obstructed",
    "没有读取到带发布日期": "weixinmp_article_card_missing",
    "图文没有加载完成": "weixinmp_article_load_incomplete",
    "已有一个 WeixinMp": "weixinmp_busy",
}
BACKGROUND_FAILURES = (
    "weixinmp_foreground_detected",
    "weixinmp_window_changed",
    "weixinmp_monitor_failed",
    "weixinmp_autofocus_enabled",
    "weixinmp_background_unavailable",
    "weixinmp_search_timeout",
    "weixinmp_input_not_applied",
    "weixinmp_account_not_found",
    "weixinmp_account_ambiguous",
    "weixinmp_profile_not_rendered",
    "weixinmp_profile_cache_unavailable",
    "weixinmp_profile_cache_stale",
    "weixinmp_article_identity_mismatch",
    "weixinmp_latest_unconfirmed",
    "weixinmp_article_card_missing",
    "weixinmp_article_link_not_exposed",
    "weixinmp_verification_required",
    "weixinmp_title_mismatch",
    "weixinmp_no_article",
    "weixinmp_search_limited",
    "weixinmp_search_stale",
    "weixinmp_no_exact_account",
    "weixinmp_card_changed",
    "weixinmp_body_not_rendered",
    "article_publisher_mismatch",
    "weixinmp_redirect",
    "weixinmp_http_error",
    "weixinmp_request_failed",
)


def _pipeline(
    command: str,
    source_id: UUID | None,
    account_id: str | None,
    data: bytes = b"",
    *,
    reading_repair: bool = False,
    workspace: str | None = None,
) -> dict:
    if workspace is None:
        args = [*compose_command(reader=command == "ingest"), "api"]
    elif CONTAINER_ID.fullmatch(workspace):
        args = ["docker", "exec", "-i", workspace]
    else:
        raise ValueError("invalid_wechat_runtime")
    args.extend(["python", "-m", "scripts.persist_weixinmp", command])
    if command == "ingest" and sys.platform == "win32":
        from scripts.wechat_reading_export import reading_export

        document = json.loads(data)
        if isinstance(document, dict):
            # Only a fresh response from the pinned host may supply a reading page.
            document.pop("readingPage", None)
            document.pop("readingError", None)
            with measure_stage("detail"):
                data = json.dumps(reading_export(document), ensure_ascii=False).encode()
    if source_id is not None:
        args.append(str(source_id))
    if reading_repair:
        args.append("--reading-repair")
    if account_id is not None:
        args.extend(("--account-id", account_id))
    try:
        proc = subprocess.run(
            args,
            cwd=ROOT,
            input=data,
            capture_output=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        forward_timings(error.stderr or b"")
        raise
    forward_timings(proc.stderr)
    try:
        result = json.loads(proc.stdout)
    except ValueError as error:
        raise RuntimeError("pipeline_process_failed") from error
    if proc.returncode and not result.get("failures"):
        raise RuntimeError(result.get("error", "pipeline_process_failed"))
    return result


def _desktop_observation(output: str) -> dict:
    counts = ("samples", "foreground_changes", "window_changes", "pointer_changes")
    flags = ("wechat_foreground", "minimized_before", "minimized_after")
    for line in output.splitlines():
        if not line.startswith("WEIXINMP_MONITOR "):
            continue
        try:
            data = json.loads(line.partition(" ")[2])
            if (
                isinstance(data, dict)
                and all(type(data.get(key)) is int and data[key] >= 0 for key in counts)
                and all(type(data.get(key)) is bool for key in flags)
            ):
                return {key: data[key] for key in counts + flags}
        except ValueError:
            continue
    return {}


@measure_stage("discovery")
def _latest(
    account: str,
    subject: str,
    *,
    no_mouse: bool = False,
    collector_type: str = "weixinmp_v1",
    desktop: dict | None = None,
    link_only: bool = False,
    rendered: bool = False,
    timings: dict | None = None,
) -> bytes:
    package = PACKAGES[collector_type]
    no_mouse = no_mouse or collector_type == "weixinmp_v2"
    exe = package / (
        "WeixinMp-Background.exe" if collector_type == "weixinmp_v2" else "WeixinMp-Python.exe"
    )
    python = os.environ.get(V1_PYTHON_ENV) if collector_type == "weixinmp_v1" and no_mouse else None
    args = [python, "-m", "scripts.weixinmp_fast", "latest"] if python else [str(exe), "latest"]
    handoff = link_only or rendered
    if handoff:
        from scripts.collector_timing import TIMING_ENV

        python = v1_python()
        if collector_type != "weixinmp_v1" or not no_mouse or not python:
            raise RuntimeError("weixinmp_link_runtime_unavailable")
        args = [
            python,
            "-m",
            "scripts.weixinmp_fast",
            "--rendered" if rendered else "--link-only",
            "latest",
        ]
    if no_mouse:
        args.append("--no-mouse")
        if collector_type == "weixinmp_v2":
            # The original --no-mouse flag by itself may restore minimized windows.
            args.append("--background")
    if account.startswith("-") or subject.startswith("-"):
        args.append("--")
    args.append(account)
    if subject:
        args.append(subject)
    try:
        proc = subprocess.run(
            args,
            cwd=ROOT if python else package,
            capture_output=True,
            timeout=120,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if no_mouse else 0,
            **({"env": {**os.environ, TIMING_ENV: "1"}} if handoff else {}),
        )
    except FileNotFoundError as error:
        raise RuntimeError("weixinmp_package_missing") from error
    if timings is not None and handoff:
        from scripts.collector_timing import stage_durations_ms

        timings.update(stage_durations_ms(proc.stderr, stages=WECHAT_STAGES))
    elif python:
        forward_timings(proc.stderr, stages=WECHAT_STAGES)
    output = proc.stderr.decode("utf-8", errors="replace")
    if desktop is not None and collector_type == "weixinmp_v2":
        desktop.update(_desktop_observation(output))
    if proc.returncode:
        for line in output.splitlines():
            if line in BACKGROUND_FAILURES:
                raise RuntimeError(line)
        if handoff:
            for line in output.splitlines():
                if line.startswith("LINK_ERROR "):
                    parts = line.split()
                    if (
                        len(parts) == 3
                        and parts[1] in ("launch", "search", "profile", "card", "article", "body")
                        and parts[2].isascii()
                        and parts[2].isidentifier()
                    ):
                        fallback = f"weixinmp_{parts[1]}_{parts[2]}"[:64]
                        break
            else:
                fallback = "weixinmp_link_exit"
        else:
            fallback = f"weixinmp_exit_{proc.returncode}"
        reason = next(
            (code for phrase, code in WINDOWS_FAILURES.items() if phrase in output),
            fallback,
        )
        raise RuntimeError(reason)
    if len(proc.stdout) > MAX_BYTES:
        raise RuntimeError("collector_output_too_large")
    if any(
        reason in output
        for reason in ("微信页签未能全部关闭", "微信页签归属未能确认", "微信标签页未能自动关闭")
    ):
        print("本次采集仍有未关闭的微信页签。", file=sys.stderr)
    return proc.stdout


def _profile_latest(source: dict) -> bytes:
    if not source["external_account_id"]:
        raise RuntimeError("weixinmp_article_identity_mismatch")
    proc = subprocess.run(
        ["uv", "run", "--offline", "scripts/read_wechat_latest.py"],
        cwd=ROOT,
        input=json.dumps(source).encode(),
        capture_output=True,
        timeout=100,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if len(proc.stdout) > MAX_BYTES:
        raise RuntimeError("collector_output_too_large")
    if proc.returncode:
        reason = json.loads(proc.stdout or b"{}").get("error")
        raise RuntimeError(
            reason if reason in BACKGROUND_FAILURES else "weixinmp_background_unavailable"
        )
    return proc.stdout


def main() -> int:
    """Run one batch serially. An explicitly supplied export skips desktop collection."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", type=UUID, nargs="+", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--run-weixinmp", action="store_true", help="Use the logged-in Windows desktop"
    )
    mode.add_argument("--json-file", type=Path, help="Reuse an existing UTF-8 latest export")
    mode.add_argument(
        "--profile-only",
        action="store_true",
        help="Verify the cached head without desktop automation",
    )
    parser.add_argument("--refresh-after-ms", type=int, default=0)
    parser.add_argument("--subject", default="", help="Certification subject for one account")
    parser.add_argument("--account-id", help="Expected WeChat account ID for one account")
    parser.add_argument(
        "--reading-repair",
        action="store_true",
        help="Require original page when replaying a local export, without auto-generating summaries",
    )
    parser.add_argument("--collector-type", choices=tuple(PACKAGES), default="weixinmp_v1")
    parser.add_argument("--worker-container", help=argparse.SUPPRESS)
    parser.add_argument(
        "--no-mouse", action="store_true", help="Do not use global mouse or keyboard input"
    )
    args = parser.parse_args()
    if args.profile_only and (
        args.collector_type != "weixinmp_v2" or args.subject or args.account_id
    ):
        parser.error("Profile-only reads require v2 and a stored account ID")
    if args.reading_repair and not args.json_file:
        parser.error("Reading repair requires --json-file")
    if len(args.source_id) > 1 and (args.json_file or args.subject or args.account_id):
        parser.error("JSON replay, subject and account ID each require exactly one source")
    if (args.run_weixinmp or args.profile_only) and sys.platform != "win32":
        parser.error("The bundled collector requires an interactive Windows session")
    failed = False
    for source_id in dict.fromkeys(args.source_id):
        desktop = {}
        try:
            if args.json_file:
                with args.json_file.open("rb") as export:
                    data = export.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise RuntimeError("collector_output_too_large")
            else:
                with measure_stage("wechat_describe"):
                    source = _pipeline(
                        "describe", source_id, args.account_id, workspace=args.worker_container
                    )
                if (
                    args.account_id
                    and source["external_account_id"]
                    and args.account_id != source["external_account_id"]
                ):
                    raise RuntimeError("configured_account_id_mismatch")
                if args.profile_only:
                    data = _profile_latest({**source, "after_ms": args.refresh_after_ms})
                else:
                    data = _latest(
                        source["account"],
                        args.subject,
                        no_mouse=args.no_mouse,
                        collector_type=args.collector_type,
                        desktop=desktop,
                    )
            result = _pipeline(
                "ingest",
                source_id,
                args.account_id,
                data,
                reading_repair=args.reading_repair or args.profile_only,
                workspace=args.worker_container,
            )
            if result.get("failures"):
                failed = True
                result["failures"] = len(result["failures"])
        except (OSError, subprocess.TimeoutExpired, RuntimeError, ValueError) as error:
            failed = True
            result = {
                "source_id": str(source_id),
                "error": str(error) if isinstance(error, RuntimeError) else type(error).__name__,
            }
        if args.run_weixinmp or args.profile_only:
            result["collector_type"] = args.collector_type
        if desktop:
            result["desktop"] = desktop
        print(json.dumps(result, ensure_ascii=True), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
