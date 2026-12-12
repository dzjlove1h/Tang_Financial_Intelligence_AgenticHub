"""One search on the dedicated WeChat desktop; the probe never controls the actual client."""

import ctypes
import time
from ctypes import wintypes
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import probe_form
import pywintypes
import win32api
import win32con as wc
import win32event
import win32gui as gui
import win32process as proc
from isolated_desktop import Blocked, _verify_client, client_ids, top_windows
from WeixinMp import ACCOUNT_DESCRIPTION, Win32
from WeixinMpProfile import ProfileError, article_head, read_profiles
from WeixinMpRendered import PROFILE, SEARCH, BackgroundError, SearchControls


def _wait(desk, read, code, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        desk.check()
        value = read()
        if value:
            return value
        time.sleep(0.18)
    raise Blocked(code)


def _matching(entries, query, subject):
    names = {query.casefold(), query.casefold() + " 公众号"}
    found = []
    for control, label in entries:
        marker = ACCOUNT_DESCRIPTION.search(label)
        if marker and label[: marker.start()].strip().casefold() in names:
            if subject.casefold() in label.casefold():
                found.append((control, label))
    if len(found) > 1:
        raise Blocked("weixinmp_account_ambiguous")
    return found[0] if found else None


def _profile(query):
    records = read_profiles({query})
    if query in records and not records[query]:
        raise Blocked("weixinmp_account_ambiguous")
    return records.get(query)


def _fresh_head(record, query, identifier, previous, start_ms):
    if not record:
        return None
    account = record["AccountInfo"]
    if (account["NickName"], account["UserName"]) != (query, identifier):
        raise Blocked("weixinmp_profile_identity_mismatch")
    # Both a new write and a current server time are required. Old snapshots never qualify.
    updated = int(record["updateTime"])
    server = int(record["TimeNow"])
    if (
        updated <= int(previous.get("updateTime", 0))
        or updated < start_ms
        or server <= int(previous.get("TimeNow", 0))
        or server < start_ms // 1000 - 1
    ):
        return None
    return article_head(record)


def _verify_id(identifier, expected):
    if not identifier or (expected and expected != identifier):
        raise Blocked("weixinmp_profile_identity_mismatch")


class ProbeControls(SearchControls):
    """Exercise the same ValuePattern/InvokePattern submission on the diagnostic form."""

    def item(self, key):
        self.guard()
        try:
            child = gui.GetDlgItem(self.handle, key)
        except pywintypes.error:
            return None
        if child:
            return self.ui.ElementFromHandle(child)
        return None

    def controls(self):
        return (
            self.pattern(self.item(probe_form.FIELD), "Value"),
            self.pattern(self.item(probe_form.SUBMIT), "Invoke"),
        )


def probe(desk, query, expected, stages):
    """Submit to a local test window and verify a real snapshot's article, never latest."""
    process = desk.launch_probe()
    hwnd = None
    try:

        def form():
            if win32event.WaitForSingleObject(process, 0) == wc.WAIT_OBJECT_0:
                raise Blocked("test_process_exited")
            return next(
                (
                    h
                    for h in top_windows()
                    if gui.IsWindowVisible(h)
                    and gui.GetClassName(h) == probe_form.CLASS
                    and gui.GetWindowText(h) == desk.token
                ),
                None,
            )

        hwnd = _wait(desk, form, "test_window_missing", 18)
        # Both virtualenv and PyInstaller may create a child interpreter.
        desk.monitor.child = proc.GetWindowThreadProcessId(hwnd)[1]
        desk.require_window(hwnd)
        stages.append("isolated_test_window")
        controls = ProbeControls(hwnd, lambda: desk.require_window(hwnd))
        controls.submit(query)
        stages.append("test_search_submitted")
        card = _wait(desk, lambda: controls.item(probe_form.RESULT), "test_card_missing")
        if not _matching([(card, card.CurrentName)], query, ""):
            raise Blocked("weixinmp_profile_not_rendered")
        desk.require_window(hwnd)
        controls.pattern(card, "Invoke").Invoke()
        label = _wait(desk, lambda: controls.item(probe_form.PROFILE), "test_open_failed")
        identifier = label.CurrentName
        _verify_id(identifier, expected)
        stages.append("test_card_opened")
    finally:
        if hwnd and gui.IsWindow(hwnd):
            desk.require_window(hwnd)
            gui.PostMessage(hwnd, wc.WM_CLOSE, 0, 0)
        closed = win32event.WaitForSingleObject(process, 4000) == wc.WAIT_OBJECT_0
        process.Close()
        if not closed:
            raise Blocked("test_window_not_closed")
    desk.check()
    record = _profile(query)
    if not record:
        raise Blocked("weixinmp_profile_not_rendered")
    head = article_head(record)
    _verify_id(head.identifier, identifier)
    stages.append("snapshot_read")
    data = head.fetch(confirmed=False)
    stages.append(data["bodySource"])
    return {"mode": "probe", "liveSearch": False, "snapshot": data}


def _document_handles(desk):
    ids = client_ids()
    found = set()

    def inspect(hwnd, _):
        if ids.get(
            proc.GetWindowThreadProcessId(hwnd)[1]
        ) == "wechatappex.exe" and gui.GetClassName(hwnd).startswith("Chrome_WidgetWin_"):
            found.add(hwnd)
        return True

    for parent in desk.private_clients():
        inspect(parent, 0)
        gui.EnumChildWindows(parent, inspect, None)
    return found


class ClientControls(SearchControls):
    """Limit all UI operations to known WeChat windows on this non-input desktop."""

    def __init__(self, desk):
        self.desk = desk
        super().__init__(0, self.guard_target)

    def guard_target(self):
        self.desk.require_window(self.handle)

    def pages(self, kind):
        import comtypes

        for hwnd in _document_handles(self.desk):
            self.desk.require_window(hwnd)
            try:
                root = self.ui.ElementFromHandle(hwnd)
                doc = self.find(root, "ControlType", self.m.UIA_DocumentControlTypeId)
                if not doc:
                    continue
                url = self.pattern(doc, "Value").CurrentValue
                if url and url.partition("?")[0] == kind:
                    yield hwnd, doc, parse_qs(urlsplit(url).query)
            except (OSError, comtypes.COMError, BackgroundError):
                continue

    def locate_search(self):
        pages = list(self.pages(SEARCH))
        if len(pages) > 1:
            raise Blocked("multiple_search_windows")
        if pages:
            self.handle = pages[0][0]
            return True
        return False

    def open_search(self, main):
        if self.locate_search():
            return
        # The same WeChat 4.2.1.52 Discover and Search shortcuts as the original script.
        # Only directed messages on the isolated desktop. Never send global mouse input.
        win = Win32(no_mouse=True)
        post = win.PostMessageW

        def guarded_post(hwnd, msg, wparam, lparam):
            self.desk.require_window(hwnd)
            if gui.GetAncestor(hwnd, wc.GA_ROOT) != main:
                raise Blocked("unexpected_search_target")
            return post(hwnd, msg, wparam, lparam)

        win.PostMessageW = guarded_post
        for x, y in ((31, 255), (125, 200)):
            self.desk.require_window(main)
            win.click_window_point(main, x, y)
            time.sleep(0.7)
            if self.locate_search():
                return
        _wait(self.desk, self.locate_search, "weixinmp_search_page_missing")

    def match(self, query, subject):
        self.guard_target()
        page = self.search_page(self.handle)
        if not page:
            return None
        doc, url = page
        params = parse_qs(urlsplit(url).query)
        if params.get("type") not in (["0"], ["51"]) or params.get("query") != [query]:
            return None
        buttons = doc.FindAll(
            self.m.TreeScope_Descendants,
            self.ui.CreatePropertyCondition(
                self.m.UIA_ControlTypePropertyId, self.m.UIA_ButtonControlTypeId
            ),
        )
        items = [buttons.GetElement(i) for i in range(buttons.Length)]
        return _matching([(b, b.CurrentName or "") for b in items], query, subject)

    def open_profile(self, card, query):
        self.guard_target()
        self.pattern(card, "Invoke").Invoke()

        def matching():
            pages = [
                (hwnd, params.get("userName", [""])[0])
                for hwnd, _, params in self.pages(PROFILE)
                if params.get("showName") == [query]
            ]
            if len(pages) > 1:
                raise Blocked("weixinmp_account_ambiguous")
            return pages[0] if pages else None

        return _wait(self.desk, matching, "weixinmp_profile_not_rendered", 18)


def _main_window(desk):
    ids = client_ids()
    mains = [
        h
        for h, pid in desk.private_clients().items()
        if ids.get(pid) == "weixin.exe"
        and gui.GetWindowText(h) == "微信"
        and gui.GetClassName(h).startswith("Qt")
    ]
    if len(mains) > 1:
        raise Blocked("multiple_clients")
    if not mains:
        return None
    hwnd = mains[0]
    desk.require_window(hwnd)
    _, pid = proc.GetWindowThreadProcessId(hwnd)
    handle = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        query = ctypes.windll.kernel32.QueryFullProcessImageNameW
        if not query(wintypes.HANDLE(int(handle)), 0, path, ctypes.byref(size)):
            raise Blocked("client_path_required")
        exe = Path(path.value)
    finally:
        handle.Close()
    _verify_client(exe)
    if gui.IsIconic(hwnd) or not gui.IsWindowVisible(hwnd):
        desk.require_window(hwnd)
        gui.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
        time.sleep(0.4)
    _, _, width, height = gui.GetClientRect(hwnd)
    if width < 600 or height < 400:
        raise Blocked("weixinmp_login_required")
    return hwnd


def collect(desk, args, stages):
    """Search a live isolated client. A profile existing before the click is insufficient."""
    if desk.probe:
        raise Blocked("desktop_not_isolated")
    if not desk.private_clients():
        if client_ids():
            raise Blocked("existing_client")
        if not args.start:
            raise Blocked("isolated_client_not_started")
        desk.launch_client(args.start)
        stages.append("isolated_client_launched")
    main = _wait(desk, lambda: _main_window(desk), "weixinmp_login_required", 30)
    stages.append("isolated_client_verified")
    controls = ClientControls(desk)
    controls.open_search(main)
    controls.submit(args.account)
    stages.append("search_submitted")
    card, label = _wait(
        desk, lambda: controls.match(args.account, args.subject), "weixinmp_account_not_found", 18
    )
    stages.append("account_matched")
    if args.command == "search":
        return {"mode": "search", "liveSearch": True, "cards": [label]}
    try:
        old = _profile(args.account)
    except ProfileError as exc:
        # A new client's profile store can be created by the first successful navigation.
        if str(exc) != "weixinmp_profile_cache_unavailable":
            raise
        old = None
    expected = args.account_id or (old["AccountInfo"]["UserName"] if old else None)
    start = int(time.time() * 1000)
    hwnd, identifier = controls.open_profile(card, args.account)
    _verify_id(identifier, expected)
    stages.append("profile_opened")

    def fresh():
        desk.require_window(hwnd)
        try:
            return _fresh_head(_profile(args.account), args.account, identifier, old or {}, start)
        except ProfileError as exc:
            if str(exc) not in (
                "weixinmp_profile_cache_unavailable",
                "weixinmp_article_card_missing",
            ):
                raise
            return None

    head = _wait(desk, fresh, "weixinmp_profile_not_refreshed", 20)
    stages.append("profile_refreshed")
    desk.check()
    data = head.fetch(confirmed=True)
    stages.append("public_article_verified")
    return {**data, "freshness": "profile_refreshed", "mode": "latest", "liveSearch": True}
