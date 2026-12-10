"""Run the bundled Windows WeChat collector and transfer results into the Compose pipeline."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from scripts.collector_timing import TIMING_ENV, forward_timings, measure_stage
from scripts.weixinmp_adapter import MAX_BYTES

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tools" / "WeixinMp-Python-Windows-x64" / "WeixinMp-Python-Windows-x64"
WINDOWS_FAILURES = {
    "多个公众号": "weixinmp_account_ambiguous",
    "没有找到名称匹配": "weixinmp_account_not_found",
    "登录电脑微信": "weixinmp_login_required",
    "未能切到前台": "weixinmp_window_not_foreground",
    "没有保持在前台": "weixinmp_window_not_foreground",
    "目标控件被其他窗口遮挡": "weixinmp_window_obstructed",
    "没有读取到带发布日期": "weixinmp_article_card_missing",
    "图文没有加载完成": "weixinmp_article_load_incomplete",
    "已有一个 WeixinMp": "weixinmp_busy",
}


def _pipeline(
    command: str, source_id: UUID | None, account_id: str | None, data: bytes = b""
) -> dict:
    args = [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "-e",
        TIMING_ENV,
        "-v",
        f"{ROOT}:/workspace:ro",
        "-w",
        "/workspace",
        "api",
        "python",
        "-m",
        "scripts.persist_weixinmp",
        command,
    ]
    if source_id is not None:
        args.append(str(source_id))
    if account_id is not None:
        args.extend(("--account-id", account_id))
    try:
        proc = subprocess.run(
            args, cwd=ROOT, input=data, capture_output=True, timeout=600, check=False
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


@measure_stage("discovery")
def _latest(account: str, subject: str, *, no_mouse: bool = False) -> bytes:
    exe = PACKAGE / "WeixinMp-Python.exe"
    args = [str(exe), "latest"]
    if no_mouse:
        args.append("--no-mouse")
    args.append(account)
    if subject:
        args.append(subject)
    proc = subprocess.run(args, cwd=PACKAGE, capture_output=True, timeout=120, check=False)
    output = proc.stderr.decode("utf-8", errors="replace")
    if proc.returncode:
        reason = next(
            (code for phrase, code in WINDOWS_FAILURES.items() if phrase in output),
            f"weixinmp_exit_{proc.returncode}",
        )
        raise RuntimeError(reason)
    if len(proc.stdout) > MAX_BYTES:
        raise RuntimeError("collector_output_too_large")
    if "微信页签未能全部关闭" in output or "微信页签归属未能确认" in output:
        print("本次采集仍有未关闭的微信页签。", file=sys.stderr)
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
    parser.add_argument("--subject", default="", help="Certification subject for one account")
    parser.add_argument("--account-id", help="Expected WeChat account ID for one account")
    parser.add_argument(
        "--no-mouse", action="store_true", help="Do not use global mouse or keyboard input"
    )
    args = parser.parse_args()
    if len(args.source_id) > 1 and (args.json_file or args.subject or args.account_id):
        parser.error("JSON replay, subject and account ID each require exactly one source")
    if args.run_weixinmp and sys.platform != "win32":
        parser.error("The bundled collector requires an interactive Windows session")
    failed = False
    for source_id in dict.fromkeys(args.source_id):
        try:
            if args.json_file:
                with args.json_file.open("rb") as export:
                    data = export.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise RuntimeError("collector_output_too_large")
            else:
                source = _pipeline("describe", source_id, args.account_id)
                if (
                    args.account_id
                    and source["external_account_id"]
                    and args.account_id != source["external_account_id"]
                ):
                    raise RuntimeError("configured_account_id_mismatch")
                data = _latest(source["account"], args.subject, no_mouse=args.no_mouse)
            result = _pipeline("ingest", source_id, args.account_id, data)
            if result.get("failures"):
                failed = True
                result["failures"] = len(result["failures"])
        except (OSError, subprocess.TimeoutExpired, RuntimeError) as error:
            failed = True
            result = {
                "source_id": str(source_id),
                "error": str(error) if isinstance(error, RuntimeError) else type(error).__name__,
            }
        print(json.dumps(result, ensure_ascii=True), flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
