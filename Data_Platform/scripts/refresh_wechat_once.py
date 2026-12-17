# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pythonnet==3.2.1", "cramjam==2.15.0"]
# ///
"""Attended, single-account refresh. Never run this from a background reader or scheduler."""

import argparse
import ctypes
import json
import re
import sys
import time
from importlib import import_module
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.read_wechat_latest import PACKAGE, read_latest

v1 = import_module("tools.WeixinMp-Python-Windows-x64.WeixinMp-Python-Windows-x64.WeixinMp")


def _profile(reader, name):
    rows = reader.read_profiles({name})
    if name not in rows:
        raise RuntimeError("weixinmp_profile_not_rendered")
    if not rows[name]:
        raise RuntimeError("weixinmp_account_ambiguous")
    return rows[name]


def _cards(ui, host, name):
    """Re-read the same results after navigation. Never resubmit a slow query."""
    root = ui.root(host)
    page = ui.find_page(root, v1.SEARCH_PAGE)
    if page is None:
        return None
    url = ui.value(page)
    query = parse_qs(urlsplit(url).query)
    if (
        url.partition("?")[0] != v1.SEARCH_PAGE
        or query.get("type") not in (["51"], ["0"])
        or query.get("query") != [name]
    ):
        raise RuntimeError("weixinmp_search_stale")
    for item in ui.elements(page, ui.types.Text):
        message = item.Current.Name or ""
        if re.search("安全验证|请完成验证|点击完成验证", message):
            raise RuntimeError("weixinmp_verification_required")
        if re.search("过于频繁|搜索太频繁", message):
            raise RuntimeError("weixinmp_search_limited")
    return ui.account_cards(page)


def _target(ui, host, name, subject):
    matches = []
    for button, label in _cards(ui, host, name) or ():
        header = v1.ACCOUNT_DESCRIPTION.split(label, maxsplit=1)[0].strip()
        if header != name and not header.startswith(name + " "):
            continue
        issuer = header[len(name) :].strip().removeprefix("公众号 ").strip()
        if not subject or issuer == subject:
            matches.append(button)
    if len(matches) > 1:
        raise RuntimeError("weixinmp_account_ambiguous")
    return matches[0] if matches else None


def _fresh(reader, name, uid, before, start_ms):
    rows = reader.read_profiles({name})
    if name not in rows:
        return None
    row = rows[name]
    if not row:
        raise RuntimeError("weixinmp_account_ambiguous")
    if row["AccountInfo"]["UserName"] != uid or row["AccountInfo"]["NickName"] != name:
        raise RuntimeError("weixinmp_profile_identity_mismatch")
    server, written = int(row["TimeNow"]), int(row["updateTime"])
    if (
        server <= int(before.get("TimeNow", 0))
        or written <= int(before.get("updateTime", 0))
        or server < start_ms // 1000
        or written < start_ms
    ):
        return None
    if max(server, written / 1000) > time.time() + 5:
        raise RuntimeError("weixinmp_latest_unconfirmed")
    return reader.article_head(row)


def _refresh(ui, reader, name, subject):
    old = _profile(reader, name)
    uid = old["AccountInfo"]["UserName"]
    if not uid or old["AccountInfo"]["NickName"] != name:
        raise RuntimeError("weixinmp_profile_identity_mismatch")
    if list(ui.browser_pages(v1.PROFILE_PAGE, showName=name)):
        raise RuntimeError("weixinmp_profile_already_open")
    host, _ = ui.search(name, reuse_exact=False)
    return _open_profile(ui, reader, name, uid, old, host, lambda: _target(ui, host, name, subject))


def _open_profile(ui, reader, name, uid, old, host, target):
    """Only the selected card may open a new profile. Verify its URL and both cache clocks."""
    owned = []
    started = None

    def open_match():
        nonlocal started
        card = ui.wait(target, "weixinmp_no_exact_account", seconds=8)
        started = time.time_ns() // 1_000_000
        ui.click(card, host)

    def locate():
        if started is None:
            return None
        pages = list(ui.browser_pages(v1.PROFILE_PAGE, showName=name))
        if len(pages) > 1:
            raise RuntimeError("weixinmp_account_ambiguous")
        return pages[0] if pages else None

    try:
        hwnd, doc = ui.open_tab(open_match, locate, "weixinmp_profile_not_rendered", owned)
        url = ui.value(doc)
        params = parse_qs(urlsplit(url).query)
        if uid is None:
            uid = params.get("userName", [""])[0]
        if (
            url.partition("?")[0] != v1.PROFILE_PAGE
            or not re.fullmatch(r"[A-Za-z0-9_-]{3,128}", uid)
            or params.get("userName") != [uid]
            or params.get("showName") != [name]
        ):
            raise RuntimeError("weixinmp_profile_identity_mismatch")
        tab = ui.wait(
            lambda: ui.find(doc, ui.element.NameProperty, "文章", ui.types.TabItem),
            "weixinmp_article_card_missing",
        )
        ui.click(tab, hwnd)
        return ui.wait(
            lambda: _fresh(reader, name, uid, old, started),
            "weixinmp_profile_not_refreshed",
            seconds=20,
        )
    finally:
        ui.close_tabs(owned)


def _collect(ui, reader, name, subject):
    with ui.exclusive():
        head = _refresh(ui, reader, name, subject)
    # The client is released before any public HTTP request. Never click a transient article card.
    article = read_latest(reader, name, head.identifier)
    if reader.article_head(_profile(reader, name)) != head:
        raise RuntimeError("weixinmp_latest_unconfirmed")
    return dict(article, freshness="profile_refreshed", observed=head.observed)


def main(argv: list[str] | None = None) -> int:
    """Run one explicitly attended refresh. Bad arguments raise SystemExit. Failures return 1."""
    parser = argparse.ArgumentParser(
        description="单次搜索已知公众号并核实最新头条，可能占用微信", allow_abbrev=False
    )
    parser.add_argument("account")
    parser.add_argument("--subject", default="", help="搜索卡片显示的完整认证主体")
    parser.add_argument("--allow-desktop", action="store_true", required=True)
    args = parser.parse_args(argv)
    name = args.account.strip()
    if not name or len(name) > 100 or not name.isprintable():
        parser.error("请输入完整公众号名称")
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        parser.error("仅支持 64 位 Windows")
    sys.path.insert(0, str(PACKAGE))
    import WeixinMpProfile as reader

    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        return 1
    try:
        result = _collect(v1.WeixinAutomation(no_mouse=True), reader, name, args.subject.strip())
        print(json.dumps(result))
        return 0
    except Exception as exc:
        code = str(exc)
        if not re.fullmatch(r"weixinmp_[a-z_]{1,80}", code):
            code = "weixinmp_refresh_failed"
        print(json.dumps({"error": code}), file=sys.stderr)
        return 1
    finally:
        ole.CoUninitialize()


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
