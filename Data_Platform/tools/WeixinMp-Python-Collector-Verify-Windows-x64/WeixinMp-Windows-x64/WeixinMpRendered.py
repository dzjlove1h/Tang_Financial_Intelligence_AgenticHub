"""Read already-rendered WeChat pages, never open a tab or activate a window."""

import ctypes
import json
import re
import sys
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes
from urllib.parse import parse_qs, urlsplit

from WeixinMpProfile import article_head, read_profiles
from WeixinMpVerify import public_article_url, read_public_article

SEARCH = "weixin://resourceid/Search/app.html"
PROFILE = "weixin://resourceid/SubscriptionProfile/profile.html"
INPUT = "weixin-search-input"


class BackgroundError(RuntimeError):
    """A stable, non-sensitive failure code for the host worker."""


def _process_ids(automation, name):
    return {int(process.Id) for process in automation.process.GetProcessesByName(name)}


class WindowMonitor:
    """Sample window state while the action runs. Never restore, move or hide any window."""

    def __init__(self, automation, main, *, passive=False):
        self.passive = passive
        self.baseline = None
        self.automation = automation
        self.win = automation.win
        self.main = main
        self.user = ctypes.WinDLL("user32")
        self.ids = _process_ids(automation, "Weixin")
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.failure = None
        self.stats = dict(
            samples=0,
            foreground_changes=0,
            wechat_foreground=False,
            window_changes=0,
            pointer_changes=0,
            minimized_before=bool(self.win.IsIconic(main)),
            hidden_before=not bool(self.win.IsWindowVisible(main)),
        )

    def sample(self):
        if self.stats["samples"] % 20 == 0:
            self.ids.update(_process_ids(self.automation, "WeChatAppEx"))
        foreground = self.win.GetForegroundWindow()
        visible = {
            handle: bool(self.win.IsIconic(handle)) for handle in self.win.visible_windows(self.ids)
        }
        point = wintypes.POINT()
        # The UIA and sampling threads may have different DPI contexts.
        if not self.user.GetPhysicalCursorPos(ctypes.byref(point)):
            self.failure = "weixinmp_monitor_failed"
            raise BackgroundError(self.failure)
        pointer = (point.x, point.y)
        if not self.stats["samples"]:
            self.initial = visible
            if getattr(self, "passive", False) and not visible:
                self.baseline = foreground
        else:
            if foreground != self.foreground:
                self.baseline = None
            self.stats["pointer_changes"] += int(self.pointer != pointer)
            self.stats["foreground_changes"] += int(self.foreground != foreground)
        self.foreground, self.pointer = foreground, pointer
        self.stats["samples"] += 1
        if self.win.process_id(foreground) in self.ids:
            self.stats["wechat_foreground"] = True
            if foreground != getattr(self, "baseline", None):
                self.failure = "weixinmp_foreground_detected"
        if visible != self.initial:
            self.stats["window_changes"] += 1
            self.failure = "weixinmp_window_changed"

    def poll(self):
        try:
            # Keep the first, periodic and final samples on one DPI-aware thread.
            # Loading UI Automation must not change the monitor's coordinate space.
            set_dpi = self.user.SetThreadDpiAwarenessContext
            set_dpi.argtypes = (wintypes.HANDLE,)
            set_dpi.restype = wintypes.HANDLE
            if not set_dpi(wintypes.HANDLE(-4)):
                raise BackgroundError("weixinmp_monitor_failed")
            self.sample()
            self.ready.set()
            while not self.stop.wait(0.015):
                self.sample()
            self.sample()
        except Exception:
            self.failure = "weixinmp_monitor_failed"
        finally:
            self.ready.set()

    def check(self):
        if self.failure:
            raise BackgroundError(self.failure)
        foreground = self.win.GetForegroundWindow()
        if self.win.process_id(foreground) in self.ids and foreground != getattr(
            self, "baseline", None
        ):
            self.stats["wechat_foreground"] = True
            self.failure = "weixinmp_foreground_detected"
            raise BackgroundError(self.failure)

    @contextmanager
    def observe(self):
        thread = threading.Thread(target=self.poll, daemon=True)
        thread.start()
        try:
            if not self.ready.wait(5):
                self.failure = "weixinmp_monitor_failed"
            self.check()
            yield
        finally:
            # Include delayed UI changes even when a search fails or the profile is missing.
            time.sleep(0.45)
            self.stop.set()
            thread.join(timeout=2)
            if thread.is_alive():
                self.failure = "weixinmp_monitor_failed"
            self.stats["minimized_after"] = bool(self.win.IsIconic(self.main))
            if "hidden_before" in self.stats:
                self.stats["hidden_after"] = not bool(self.win.IsWindowVisible(self.main))
            print("WEIXINMP_MONITOR", json.dumps(self.stats), file=sys.stderr, flush=True)
            self.check()


def _chrome_windows(automation):
    """Include offscreen Chromium children whose parent is minimized."""
    user = ctypes.WinDLL("user32")
    chrome = _process_ids(automation, "WeChatAppEx")
    clients = _process_ids(automation, "Weixin") | chrome
    found = set()
    win = automation.win

    @win.enum_proc
    def child(handle, _):
        if win.process_id(handle) in chrome:
            name = ctypes.create_unicode_buffer(128)
            user.GetClassNameW(wintypes.HWND(handle), name, len(name))
            if name.value.startswith("Chrome_WidgetWin_"):
                found.add(handle)
        return True

    @win.enum_proc
    def parent(handle, _):
        if win.process_id(handle) in clients:
            child(handle, 0)
            user.EnumChildWindows(wintypes.HWND(handle), child, 0)
        return True

    win.enum_windows(parent, 0)
    return found


def _documents(automation):
    for handle in _chrome_windows(automation):
        try:
            root = automation.root(handle)
            for doc in automation.elements(root, automation.types.Document):
                value = automation.value(doc)
                if value.partition("?")[0] in (SEARCH, PROFILE) or public_article_url(value):
                    yield handle, doc, value
        except automation.ui_errors:
            continue


class SearchControls:
    """Only the search field and its own search button can receive actions."""

    def __init__(self, handle, guard):
        import comtypes.client as client

        self.m = client.GetModule("UIAutomationCore.dll")
        self.ui = client.CreateObject(self.m.CUIAutomation8, interface=self.m.IUIAutomation2)
        self.ui.AutoSetFocus = False
        if self.ui.AutoSetFocus:
            raise BackgroundError("weixinmp_autofocus_enabled")
        self.handle = handle
        self.guard = guard

    def find(self, parent, key, value):
        property_id = getattr(self.m, "UIA_" + key + "PropertyId")
        return parent.FindFirst(
            self.m.TreeScope_Descendants, self.ui.CreatePropertyCondition(property_id, value)
        )

    def pattern(self, element, name):
        pattern = element and element.GetCurrentPattern(
            getattr(self.m, "UIA_" + name + "PatternId")
        )
        if not pattern:
            raise BackgroundError("weixinmp_background_unavailable")
        return pattern.QueryInterface(getattr(self.m, "IUIAutomation" + name + "Pattern"))

    def search_page(self, handle):
        root = self.ui.ElementFromHandle(handle)
        doc = self.find(root, "ControlType", self.m.UIA_DocumentControlTypeId)
        if not doc:
            return None
        url = self.pattern(doc, "Value").CurrentValue
        return (doc, url) if url.partition("?")[0] == SEARCH else None

    def locate(self, automation):
        candidates = []
        for h in _chrome_windows(automation):
            try:
                page = self.search_page(h)
            except (OSError, ctypes.COMError, BackgroundError):
                continue
            if page:
                candidates.append((h, page))
        if len(candidates) != 1:
            raise BackgroundError("weixinmp_background_unavailable")
        self.handle, page = candidates[0]
        return page

    def controls(self):
        page = self.search_page(self.handle)
        if not page:
            raise BackgroundError("weixinmp_background_unavailable")
        doc, _ = page
        field = self.find(doc, "AutomationId", INPUT)
        button = self.find(doc, "Name", "搜索")
        if not button or button.CurrentControlType != self.m.UIA_ButtonControlTypeId:
            raise BackgroundError("weixinmp_background_unavailable")
        return self.pattern(field, "Value"), self.pattern(button, "Invoke")

    def submit(self, query):
        field, _ = self.controls()
        self.guard()
        if field.CurrentIsReadOnly or self.ui.AutoSetFocus:
            raise BackgroundError("weixinmp_background_unavailable")
        old = field.CurrentValue
        retry_at = time.monotonic() + 1.6 if old != query else None
        if old != query:
            field.SetValue(query)
        # A minimized renderer updates its UIA value asynchronously. Never submit stale text.
        until = time.monotonic() + 8
        while time.monotonic() < until:
            time.sleep(0.15)
            self.guard()
            current = self.controls()[0]
            if retry_at is not None and time.monotonic() >= retry_at:
                retry_at = None
                if (
                    current.CurrentValue == old
                    and not current.CurrentIsReadOnly
                    and not self.ui.AutoSetFocus
                ):
                    self.guard()
                    current.SetValue(query)
                    continue
            if current.CurrentValue == query:
                # A minimized page may still have a pending input event after UIA reflects it.
                time.sleep(1.1)
                field, button = self.controls()
                self.guard()
                if field.CurrentValue != query or self.ui.AutoSetFocus:
                    break
                button.Invoke()
                return
        raise BackgroundError("weixinmp_input_not_applied")

    def resubmit_if_stale(self, query, previous_url):
        """Retry only the same button on an unchanged page. Never rewrite the keyword."""
        self.guard()
        field, button = self.controls()
        page = self.search_page(self.handle)
        if not page or page[1] != previous_url:
            return
        if self.ui.AutoSetFocus or field.CurrentIsReadOnly or field.CurrentValue != query:
            raise BackgroundError("weixinmp_input_not_applied")
        self.guard()
        button.Invoke()


def _matching_cards(controls, doc, query):
    wanted = {query.casefold(), query.casefold() + " 公众号"}
    m = controls.m
    buttons = doc.FindAll(
        m.TreeScope_Descendants,
        controls.ui.CreatePropertyCondition(m.UIA_ControlTypePropertyId, m.UIA_ButtonControlTypeId),
    )
    labels = [buttons.GetElement(index).CurrentName or "" for index in range(buttons.Length)]
    return [
        label
        for label in labels
        if (match := re.search(r"\s+(?:账号描述|帐号描述)\s*[：:]", label))
        and label[: match.start()].strip().casefold() in wanted
    ]


def search(automation, guard, query, *, submit=False):
    """Return exact official-account cards. Never click an account or article result."""
    controls = SearchControls(None, guard)
    doc, url = controls.locate(automation)

    def is_result(url):
        params = parse_qs(urlsplit(url).query)
        return params.get("type") in (["0"], ["51"]) and params.get("query") == [query]

    if is_result(url):
        cards = _matching_cards(controls, doc, query)
        if cards:
            return cards
    if not submit:
        return []
    controls.submit(query)
    retry_after = time.monotonic() + 5
    may_retry = not is_result(url)

    def results():
        nonlocal may_retry
        guard()
        page = controls.search_page(controls.handle)
        if page is None:
            may_retry = False
            return None
        if page[1] != url:
            may_retry = False
        if may_retry and time.monotonic() >= retry_after:
            may_retry = False
            controls.resubmit_if_stale(query, url)
        if not is_result(page[1]):
            return None
        return _matching_cards(controls, page[0], query) or None

    return automation.wait(results, "weixinmp_search_timeout")


def _read_rendered(automation, pages, query, title):
    for _, doc, url in pages:
        link = public_article_url(url)
        if not link:
            continue

        def field(key):
            item = automation.find(doc, automation.element.AutomationIdProperty, key, visible=False)
            return (item.Current.Name or "").strip() if item is not None else ""

        if field("js_name") == query and field("activity-name") == title:
            text = automation.article_text(doc)
            if text:
                return link, text
    return None


def latest(automation, query, pages):
    """Only a dated card on the matching rendered profile establishes a latest article."""
    matches = [
        (doc, parse_qs(urlsplit(url).query))
        for _, doc, url in pages
        if url.partition("?")[0] == PROFILE
        and parse_qs(urlsplit(url).query).get("showName") == [query]
    ]
    if len(matches) != 1:
        raise BackgroundError("weixinmp_profile_not_rendered")
    profile, params = matches[0]
    newest = automation.newest_card(profile)
    if not newest:
        raise BackgroundError("weixinmp_article_card_missing")
    card, day = newest
    title = re.sub(r"\s+(?:阅读|赞)\s+.*$", "", card.Current.Name).strip()
    rendered = _read_rendered(automation, pages, query, title)
    if rendered:
        url, text = rendered
    else:
        links = {
            public_article_url(automation.value(el))
            for el in [card, *automation.elements(card, automation.types.Hyperlink)]
        }
        links.discard(None)
        if len(links) != 1:
            raise BackgroundError("weixinmp_article_link_not_exposed")
        url = links.pop()
        reply = read_public_article(url, title)
        if reply["status"] != "readable":
            raise BackgroundError("weixinmp_" + reply["status"])
        text = reply["text"]
    return dict(
        account=query,
        accountId=params.get("userName", [""])[0],
        title=title,
        url=url,
        text=text,
        publishedAt=day.isoformat(),
    )


def status(automation) -> dict:
    """Read capability counts, without reporting the user's page URLs or changing the UI."""
    main = automation.weixin_window()
    monitor = WindowMonitor(automation, main)
    monitor.sample()
    pages = list(_documents(automation))
    handles = {h for h, _, url in pages if url.partition("?")[0] == SEARCH}
    controls = SearchControls(next(iter(handles), 0), monitor.check)
    ready = False
    if len(handles) == 1:
        try:
            field, _ = controls.controls()
            ready = not field.CurrentIsReadOnly
        except BackgroundError:
            pass
    return {
        "wechat_foreground": monitor.stats["wechat_foreground"],
        "minimized": monitor.stats["minimized_before"],
        "hidden": monitor.stats["hidden_before"],
        "search_ready": ready,
        "auto_set_focus": bool(controls.ui.AutoSetFocus),
        "search_pages": len(handles),
        "profile_pages": sum(url.partition("?")[0] == PROFILE for _, _, url in pages),
        "article_pages": sum(bool(public_article_url(url)) for _, _, url in pages),
    }


def run(automation, args):
    """Run a monitored search or latest request. A blocked stage never starts the UI workflow."""
    handle = automation.weixin_window()
    submit = getattr(args, "submit_search", False)
    monitor = WindowMonitor(automation, handle, passive=not submit)
    with monitor.observe():
        if args.command == "snapshot":
            profiles = read_profiles({args.account})
            if args.account not in profiles:
                raise BackgroundError("weixinmp_profile_not_rendered")
            head = article_head(profiles[args.account])
            monitor.check()
            return head.fetch(confirmed=False)
        try:
            cards = search(automation, monitor.check, args.account, submit=submit)
        except BackgroundError as exc:
            if submit or str(exc) != "weixinmp_background_unavailable":
                raise
            cards = []
        if args.command == "search":
            if cards:
                return cards
            # Do not write a keyword into an invisible Chromium window by default.
            profiles = read_profiles({args.account})
            if args.account not in profiles:
                return []
            head = article_head(profiles[args.account])
            return [head.account + " 公众号"]
        matches = [card for card in cards if args.subject.strip().casefold() in card.casefold()]
        if not matches and (args.subject or submit):
            raise BackgroundError("weixinmp_account_not_found")
        if len(matches) > 1:
            raise BackgroundError("weixinmp_account_ambiguous")
        monitor.check()
        try:
            return latest(automation, args.account, list(_documents(automation)))
        except BackgroundError as error:
            if str(error) not in (
                "weixinmp_profile_not_rendered",
                "weixinmp_article_link_not_exposed",
            ):
                raise
            profiles = read_profiles({args.account})
            if args.account not in profiles:
                raise
            head = article_head(profiles[args.account])
            if not matches:
                raise BackgroundError("weixinmp_latest_unconfirmed")
            head.confirm(matches[0], time.time())
            monitor.check()
            return head.fetch(confirmed=True)
