# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["comtypes==1.5.0", "cramjam==2.15.0", "pywin32==312"]
# ///
"""Separate Windows desktop collector. No worker routing or automatic fallback to v1/v2."""

import argparse
import json
import re
import sys
import time
from pathlib import Path

if not getattr(sys, "frozen", False):
    base = Path(__file__).resolve().parents[1]
    sys.path.insert(
        0, str(base / "WeixinMp-Python-Collector-Verify-Windows-x64" / "WeixinMp-Windows-x64")
    )

from isolated_collector import collect, probe
from isolated_desktop import Blocked, WorkMonitor, exclusive, preflight
from probe_form import run_test_window
from WeixinMpProfile import ProfileError
from WeixinMpRendered import BackgroundError


def parse_args(argv):
    parser = argparse.ArgumentParser(description="微信公众号独立桌面实验版")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="只读检查工作桌面微信")
    for name, description in (
        ("probe", "独立桌面测试窗和本机主页快照，不能证明实时最新"),
        ("search", "在独立桌面的微信中搜索"),
        ("latest", "在独立桌面的微信主动刷新主页并核验正文"),
    ):
        command = commands.add_parser(name, help=description)
        command.add_argument("account", metavar="公众号全名")
        if name != "probe":
            command.add_argument("--subject", default="", help="账号描述中的认证主体关键词")
            command.add_argument(
                "--start",
                type=Path,
                metavar="Weixin.exe",
                help="仅在本会话无微信时可启动已签名客户端",
            )
        if name != "search":
            command.add_argument("--account-id", help="已核实的公众号原始 ID")
    args = parser.parse_args(argv)
    if args.command != "status":
        args.account = args.account.strip()
        if (
            not args.account
            or len(args.account) > 128
            or re.search(r"[\x00-\x1f\x7f]", args.account)
        ):
            parser.error("请输入有效的公众号全名。")
    return args


def execute(args, monitor, stages):
    state = preflight()
    if args.command == "status":
        return {"mode": "status", **state}
    diagnostic = args.command == "probe"
    if not diagnostic and state["client_on_work_desktop"]:
        raise Blocked("existing_client")
    with exclusive():

        def run(desk):
            import pythoncom

            pythoncom.CoInitialize()
            try:
                if diagnostic:
                    return probe(desk, args.account, args.account_id, stages)
                return collect(desk, args, stages)
            finally:
                pythoncom.CoUninitialize()

        return monitor.run(run, probe=diagnostic)


def main(argv=None):
    """Print one payload only on success, plus sanitized monitoring data on stderr."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv == ["_test_window"]:
        try:
            run_test_window()
            return 0
        except Exception:
            return 1
    args = parse_args(argv)
    stages = []
    monitor = None
    start = time.monotonic()
    error = None
    try:
        monitor = WorkMonitor()
        result = execute(args, monitor, stages)
    except (Blocked, ProfileError, BackgroundError) as exc:
        error = str(exc)
    except Exception as exc:
        error = "isolated_" + type(exc).__name__
    evidence = dict(
        collector="weixinmp_v3",
        command=args.command,
        stages=stages,
        elapsed_ms=round((time.monotonic() - start) * 1000),
        error=error,
        **(monitor.stats if monitor else {}),
    )
    print("WEIXINMP_MONITOR", json.dumps(evidence), file=sys.stderr)
    if error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
