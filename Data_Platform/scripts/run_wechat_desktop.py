# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pythonnet==3.2.1", "cramjam==2.15.0"]
# ///
"""Serve explicit desktop actions from the local follow page. Never started by a collector."""

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import refresh_wechat_once as manual
from scripts.run_wechat_lookup import ROOT, _read


def _command(action, reply=None):
    response = subprocess.run(
        ["docker", "compose", "exec", "-T", "api", "python", "-m", "app.wechat_desktop", action],
        input=json.dumps(
            {"member": os.environ["DP_WECHAT_LOOKUP_MEMBER"], "reply": reply}
        ).encode(),
        cwd=ROOT,
        capture_output=True,
        timeout=20,
        check=True,
    )
    return json.loads(response.stdout) if action == "claim" else None


def _parse(label):
    parts = manual.v1.ACCOUNT_DESCRIPTION.split(label, maxsplit=1)
    if len(parts) != 2:
        return None
    header, description = parts
    name, _, issuer = " ".join(header.split()).partition(" ")
    issuer = issuer.removeprefix("公众号 ").strip()
    if not name or len(name) > 100 or not name.isprintable() or len(issuer) > 150:
        return None
    return dict(name=name, issuer=issuer, bio=" ".join(description.split())[:500])


def _search(ui, query):
    host, _ = ui.search(query, reuse_exact=False)
    # V1 may return transitional cards. Re-read the same document; never resubmit a query.
    begin = time.monotonic()
    previous = None
    stable_since = begin

    def settled():
        nonlocal previous, stable_since
        cards = manual._cards(ui, host, query)
        if cards is None:
            previous = None
            return None
        results = [row for _, label in cards if (row := _parse(label))][:20]
        identity = [(c["name"], c["issuer"]) for c in results]
        now = time.monotonic()
        if identity != previous:
            stable_since, previous = now, identity
            return None
        if now - stable_since < 0.7 or now - begin < (2 if len(results) > 1 else 5):
            return None
        return results

    return ui.wait(settled, "weixinmp_search_stale", seconds=12)


def _select(ui, reader, job):
    name, query = job["name"], job["query"]
    previous = reader.read_profiles({name})
    if name in previous and not previous[name]:
        raise RuntimeError("weixinmp_account_ambiguous")
    old = previous.get(name, {})
    uid = old["AccountInfo"]["UserName"] if old else None
    if old and (not uid or old["AccountInfo"]["NickName"] != name):
        raise RuntimeError("weixinmp_profile_identity_mismatch")
    if list(ui.browser_pages(manual.v1.PROFILE_PAGE, showName=name)):
        raise RuntimeError("weixinmp_profile_already_open")
    host, window = ui.weixin_window()
    if ui.find_page(window, manual.v1.SEARCH_PAGE, query=query) is None:
        raise RuntimeError("weixinmp_search_stale")

    def target():
        matches = [
            button
            for button, label in manual._cards(ui, host, query) or ()
            if (card := _parse(label)) and card["name"] == name and card["issuer"] == job["issuer"]
        ]
        if len(matches) != 1:
            raise RuntimeError("weixinmp_account_ambiguous" if matches else "weixinmp_search_stale")
        return matches[0]

    head = manual._open_profile(ui, reader, name, uid, old, host, target)
    result = _read(head.identifier, reader)
    if (
        result.get("uid") != head.identifier
        or result.get("name") != name
        or result.get("observed") != head.observed
        or not result.get("published")
        or reader.article_head(manual._profile(reader, name)) != head
    ):
        raise RuntimeError("weixinmp_latest_unconfirmed")
    return dict(result, issuer=job["issuer"])


def _process(job, reader):
    try:
        ui = manual.v1.WeixinAutomation(no_mouse=True)
        with ui.exclusive():
            if job["action"] == "search":
                return dict(state="ok", cards=_search(ui, job["query"]))
            if job["action"] == "select":
                return _select(ui, reader, job)
        raise RuntimeError("weixinmp_search_stale")
    except Exception as exc:
        code = str(exc)
        if not re.fullmatch(r"weixinmp_[a-z_]{1,80}", code):
            # Never log raw UI messages, paths, user input or document URLs.
            stack = traceback.extract_tb(exc.__traceback__)
            stages = [
                f"{frame.name}:{frame.lineno}"
                for frame in stack
                if Path(frame.filename).name
                in {"WeixinMp.py", "run_wechat_desktop.py", "refresh_wechat_once.py"}
            ]
            print(type(exc).__name__, *stages, file=sys.stderr, flush=True)
            code = {
                "已有一个 WeixinMp 命令在运行。": "wechat_desktop_busy",
                "微信控件已经离开可见区域。": "weixinmp_control_unavailable",
                "请先启动并登录电脑微信。": "weixinmp_login_required",
                "公众号搜索结果没有加载完成。": "weixinmp_search_stale",
            }.get(code, "weixinmp_refresh_failed")
        return dict(state=code)


def main(argv: list[str] | None = None) -> int:
    """Serve one bound member on Windows. Exit on unsafe options, lost binding or IPC errors."""
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--allow-desktop", action="store_true", required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    if (
        sys.platform != "win32"
        or ctypes.sizeof(ctypes.c_void_p) != 8
        or os.getenv("DP_WECHAT_DESKTOP") != "1"
        or not os.getenv("DP_WECHAT_LOOKUP_MEMBER")
    ):
        parser.error("请在 64 位 Windows 上启用微信桌面查询并绑定本机成员")
    sys.path.insert(0, str(manual.PACKAGE))
    import WeixinMpProfile as reader

    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        return 1
    try:
        while True:
            job = _command("claim")
            if job:
                reply = _process(job, reader)
                _command("finish", dict(reply, id=job["id"]))
                print(job["action"], reply["state"], flush=True)
            if args.once:
                return int(bool(job and reply["state"] != "ok"))
            time.sleep(1.5)
    except (subprocess.SubprocessError, ValueError, OSError):
        print("wechat_desktop_connection_error", file=sys.stderr)
        return 1
    finally:
        ole.CoUninitialize()


if __name__ == "__main__":
    sys.exit(main())
