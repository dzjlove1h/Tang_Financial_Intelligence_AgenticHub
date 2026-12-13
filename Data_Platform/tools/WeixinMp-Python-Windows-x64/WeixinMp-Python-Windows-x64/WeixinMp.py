# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pythonnet==3.2.1"]
# ///
"""Search WeChat Official Accounts and read their latest article on Windows."""

import argparse
import ctypes
import json
import os
import re
import sys
import time
import unicodedata
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

WEIXIN_VERSION = "4.2.1.52"
SEARCH_INPUT_ID = "weixin-search-input"
SEARCH_PAGE = "weixin://resourceid/Search/app.html"
PROFILE_PAGE = "weixin://resourceid/SubscriptionProfile/profile.html"
ARTICLE_PAGE = "https://mp.weixin.qq.com/s"
REQUEST_TIMEOUT = 14
SW_SHOWNOACTIVATE = 4
CWP_SKIP_UNUSABLE = 7  # Invisible, disabled and transparent child windows.
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 1
ACCOUNT_DESCRIPTION = re.compile(r"\s+(?:账号描述|帐号描述)\s*[：:]")
OTHER_SEARCH_RESULT = re.compile(r"\s+(?:小程序|视频号)$")
CARD_DATE = re.compile(r"^(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:\s|$)")
ARTICLE_DATE = re.compile(r"\d{4}年\d{1,2}月\d{1,2}日(?:\s+\d{1,2}:\d{2})?")
ARTICLE_TIME = re.compile(r"\d{4}年\d{1,2}月\d{1,2}日\s+\d{1,2}:\d{2}")
PUBLIC_LINK_KEYS = {"__biz", "mid", "idx", "sn"}


def public_article_url(value):
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme != "https" or url.netloc != "mp.weixin.qq.com":
        return None
    if re.fullmatch(r"/s/[A-Za-z0-9_-]+", url.path):
        return urlunsplit((url.scheme, url.netloc, url.path, "", ""))
    if url.path not in ("/s", "/s/index.html"):
        return None
    pairs = [(key, item) for key, item in parse_qsl(url.query) if key in PUBLIC_LINK_KEYS]
    if len(pairs) == 4 and {key for key, _ in pairs} == PUBLIC_LINK_KEYS:
        return urlunsplit((url.scheme, url.netloc, "/s", urlencode(pairs), ""))
    return None


def normalized_text(value):
    return re.sub(r"[\s\u200b\u200c\u200d\ufeff]+", "", unicodedata.normalize("NFKC", value))


def card_title(label):
    return re.sub(r"\s+(?:阅读|赞)\s+.*$", "", label).strip()


def published_day(label):
    today = date.today()
    if re.match(r"^(?:今天|刚刚|\d+(?:分钟|小时)前)(?:\s|$)", label):
        return today
    if re.match(r"^昨天(?:\s|$)", label):
        return today - timedelta(days=1)
    if re.match(r"^前天(?:\s|$)", label):
        return today - timedelta(days=2)
    relative = re.match(r"^(\d{1,3})天前(?:\s|$)", label)
    if relative:
        return today - timedelta(days=int(relative[1]))
    match = CARD_DATE.match(label)
    if not match:
        return None
    year, month, day = match.groups()
    try:
        value = date(int(year) if year else today.year, int(month), int(day))
        return value.replace(year=value.year - 1) if not year and value > today else value
    except ValueError:
        return None


class KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class MouseInput(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class InputData(ctypes.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", InputData)]


class Win32:
    def __init__(self, no_mouse=False):
        self.no_mouse = no_mouse
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        hwnd, boolean, dword = wintypes.HWND, wintypes.BOOL, wintypes.DWORD
        signatures = (
            (user32, "GetForegroundWindow", hwnd, ()),
            (user32, "GetAncestor", hwnd, (hwnd, wintypes.UINT)),
            (user32, "GetWindowThreadProcessId", dword, (hwnd, ctypes.POINTER(dword))),
            (user32, "SetProcessDpiAwarenessContext", boolean, (wintypes.HANDLE,)),
            (user32, "SetForegroundWindow", boolean, (hwnd,)),
            (user32, "IsIconic", boolean, (hwnd,)),
            (user32, "IsWindow", boolean, (hwnd,)),
            (user32, "IsWindowVisible", boolean, (hwnd,)),
            (user32, "ShowWindowAsync", boolean, (hwnd, ctypes.c_int)),
            (user32, "AttachThreadInput", boolean, (dword, dword, boolean)),
            (user32, "GetDpiForWindow", wintypes.UINT, (hwnd,)),
            (user32, "GetClipboardSequenceNumber", dword, ()),
            (user32, "SetCursorPos", boolean, (ctypes.c_int, ctypes.c_int)),
            (user32, "WindowFromPoint", hwnd, (wintypes.POINT,)),
            (user32, "IsChild", boolean, (hwnd, hwnd)),
            (user32, "ScreenToClient", boolean, (hwnd, ctypes.POINTER(wintypes.POINT))),
            (user32, "GetClientRect", boolean, (hwnd, ctypes.POINTER(wintypes.RECT))),
            (user32, "ChildWindowFromPointEx", hwnd, (hwnd, wintypes.POINT, wintypes.UINT)),
            (user32, "PostMessageW", boolean, (hwnd, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)),
            (user32, "FindWindowW", hwnd, (wintypes.LPCWSTR, wintypes.LPCWSTR)),
            (user32, "SendInput", wintypes.UINT, (wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)),
            (kernel32, "GetCurrentThreadId", dword, ()),
            (dwmapi, "DwmGetWindowAttribute", wintypes.LONG,
             (hwnd, dword, ctypes.POINTER(wintypes.RECT), dword)),
        )
        for library, name, result, arguments in signatures:
            function = getattr(library, name)
            function.restype = result
            function.argtypes = arguments
            setattr(self, name, function)
        self.enum_proc = ctypes.WINFUNCTYPE(boolean, hwnd, wintypes.LPARAM)
        self.enum_windows = user32.EnumWindows
        self.enum_windows.argtypes = (self.enum_proc, wintypes.LPARAM)
        self.enum_windows.restype = boolean
        self.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

    def foreground(self):
        return self.GetAncestor(self.GetForegroundWindow(), 2)

    def process_id(self, handle):
        process = wintypes.DWORD()
        if handle:
            self.GetWindowThreadProcessId(handle, ctypes.byref(process))
        return process.value

    def visible_windows(self, process_ids):
        handles = []

        @self.enum_proc
        def add_window(handle, _):
            if self.IsWindowVisible(handle) and self.process_id(handle) in process_ids:
                handles.append(handle)
            return True

        self.enum_windows(add_window, 0)
        return handles

    def activate(self, handle):
        if self.no_mouse:
            raise RuntimeError("不抢鼠标模式禁止主动激活微信窗口。")
        if self.IsIconic(handle):
            self.ShowWindowAsync(handle, 9)
        if self.foreground() == handle:
            return
        self.SetForegroundWindow(handle)
        if self.foreground() != handle:
            foreground_thread = self.GetWindowThreadProcessId(self.GetForegroundWindow(), None)
            current_thread = self.GetCurrentThreadId()
            attached = (
                foreground_thread
                and foreground_thread != current_thread
                and self.AttachThreadInput(current_thread, foreground_thread, True)
            )
            try:
                self.SetForegroundWindow(handle)
            finally:
                if attached:
                    self.AttachThreadInput(current_thread, foreground_thread, False)
        time.sleep(0.2)

    def send(self, events):
        if self.no_mouse:
            raise RuntimeError("不抢鼠标模式禁止发送全局键鼠输入。")
        inputs = (Input * len(events))(*events)
        if self.SendInput(len(events), inputs, ctypes.sizeof(Input)) != len(events):
            raise RuntimeError("微信窗口未接受输入。")

    def click(self, x, y, host):
        if self.no_mouse:
            self.post_click(x, y, host)
            return
        hit = self.WindowFromPoint(wintypes.POINT(x, y))
        if not host or host not in (self.GetAncestor(hit, 2), self.GetAncestor(hit, 3)):
            raise RuntimeError("目标控件被其他窗口遮挡。")
        if not self.SetCursorPos(x, y):
            raise RuntimeError("无法定位微信控件。")
        self.send([Input(0, InputData(mouse=MouseInput(flags=flag))) for flag in (2, 4)])

    def post_click(self, x: int, y: int, host: int) -> None:
        """Post a client-area click inside the verified window or raise RuntimeError."""
        if not host or not self.IsWindow(host):
            raise RuntimeError("目标微信窗口已关闭。")
        owner = self.process_id(host)
        if not owner:
            raise RuntimeError("无法确认目标微信窗口。")

        def belongs(handle):
            return handle and (handle == host or self.IsChild(host, handle))

        def client_point(handle):
            point = wintypes.POINT(x, y)
            bounds = wintypes.RECT()
            if not self.ScreenToClient(handle, ctypes.byref(point)):
                raise RuntimeError("无法计算目标窗口中的位置。")
            if not self.GetClientRect(handle, ctypes.byref(bounds)) or not (
                bounds.left <= point.x < bounds.right and bounds.top <= point.y < bounds.bottom
            ):
                raise RuntimeError("点击位置不在目标微信窗口内。")
            return point

        point = client_point(host)
        target = self.WindowFromPoint(wintypes.POINT(x, y))
        if not belongs(target):
            # The screen hit can be an unrelated window covering WeChat.
            target = host
            while True:
                child = self.ChildWindowFromPointEx(target, point, CWP_SKIP_UNUSABLE)
                if not child or child == target:
                    break
                if not belongs(child) or not self.IsChild(target, child):
                    raise RuntimeError("目标控件不属于预期微信窗口。")
                target = child
                point = client_point(target)
        if not self.IsWindow(target) or not belongs(target) or self.process_id(host) != owner:
            raise RuntimeError("目标控件不属于预期微信窗口。")
        point = client_point(target)
        if not (0 <= point.x <= 0x7FFF and 0 <= point.y <= 0x7FFF):
            raise RuntimeError("点击位置超出窗口消息的坐标范围。")
        position = point.x | (point.y << 16)
        for message, keys in ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0)):
            if not self.PostMessageW(target, message, keys, position):
                raise RuntimeError("微信窗口未接受定向点击。")

    def click_window_point(self, host, x, y):
        bounds = wintypes.RECT()
        if self.DwmGetWindowAttribute(host, 9, ctypes.byref(bounds), ctypes.sizeof(bounds)):
            raise RuntimeError("无法读取微信窗口的位置。")
        scale = self.GetDpiForWindow(host) / 96
        self.click(bounds.left + round(x * scale), bounds.top + round(y * scale), host)

    def enter_query(self, query):
        def key(vk, scan=0, flags=0):
            return Input(1, InputData(keyboard=KeyboardInput(vk, scan, flags)))

        keys = [key(0x11), key(0x41), key(0x41, flags=2), key(0x11, flags=2)]
        encoded = query.encode("utf-16-le")
        for index in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[index:index + 2], "little")
            keys.extend((key(0, unit, 4), key(0, unit, 6)))
        keys.extend((key(0x0d), key(0x0d, flags=2)))
        self.send(keys)


@dataclass(frozen=True)
class BrowserTab:
    host: int
    runtime_id: tuple[int, ...]


class WeixinAutomation:
    def __init__(self, no_mouse=False):
        from pythonnet import load

        load("netfx")
        import clr

        wpf = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "WPF"
        for assembly in ("WindowsBase", "UIAutomationTypes", "UIAutomationClient"):
            clr.AddReference(str(wpf / f"{assembly}.dll"))
        clr.AddReference("System.Windows.Forms")

        import System.Windows.Automation as automation
        from System import Array, IntPtr, InvalidOperationException
        from System.Diagnostics import Process
        from System.Runtime.InteropServices import ExternalException
        from System.Threading import AbandonedMutexException, Mutex
        from System.Windows.Automation.Text import TextPatternRangeEndpoint
        from System.Windows.Forms import Clipboard

        self.ui = automation
        self.text_endpoints = TextPatternRangeEndpoint
        self.element = automation.AutomationElement
        self.types = automation.ControlType
        self.array = Array[automation.Condition]
        self.scope = automation.TreeScope
        self.int_ptr = IntPtr
        self.process = Process
        self.mutex = Mutex
        self.clipboard = Clipboard
        self.abandoned_mutex = AbandonedMutexException
        self.invocation_error = InvalidOperationException
        self.ui_errors = (automation.ElementNotAvailableException, ExternalException, InvalidOperationException)
        self.win = Win32(no_mouse=no_mouse)

    @contextmanager
    def exclusive(self):
        mutex = self.mutex(False, r"Local\WeixinMp-InteractiveSearch")
        try:
            try:
                acquired = mutex.WaitOne(0)
            except self.abandoned_mutex:
                acquired = True
            if not acquired:
                raise RuntimeError("已有一个 WeixinMp 命令在运行。")
            try:
                yield
            finally:
                mutex.ReleaseMutex()
        finally:
            mutex.Dispose()

    def wait(self, read, message=None, seconds=REQUEST_TIMEOUT):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            try:
                result = read()
                if result is not None:
                    return result
            except self.ui_errors:
                pass
            time.sleep(0.16)
        if message:
            raise RuntimeError(message)
        return None

    def root(self, handle):
        return self.element.FromHandle(self.int_ptr(handle))

    def condition(self, *properties):
        conditions = [self.ui.PropertyCondition(key, value) for key, value in properties]
        return self.ui.AndCondition(self.array(conditions)) if len(conditions) != 1 else conditions[0]

    def find(self, root, key, value, kind=None, visible=True, children=False):
        properties = [(key, value)]
        if kind is not None:
            properties.append((self.element.ControlTypeProperty, kind))
        if visible:
            properties.append((self.element.IsOffscreenProperty, False))
        return root.FindFirst(self.scope.Children if children else self.scope.Descendants,
                              self.condition(*properties))

    def elements(self, root, kind):
        return root.FindAll(self.scope.Descendants, self.condition((self.element.ControlTypeProperty, kind)))

    @staticmethod
    def pattern(item, pattern_id):
        supported, pattern = item.TryGetCurrentPattern(pattern_id)
        return pattern if supported else None

    def value(self, item):
        pattern = self.pattern(item, self.ui.ValuePattern.Pattern)
        if pattern is None:
            return ""
        return pattern.Current.Value or ""

    @staticmethod
    def clickable_bounds(item):
        rect = item.Current.BoundingRectangle
        return None if rect.IsEmpty or rect.Width < 1 or rect.Height < 1 else rect

    def click(self, item, host):
        invoke = self.pattern(item, self.ui.InvokePattern.Pattern)
        if invoke is not None:
            invoke.Invoke()
            return
        rect = self.clickable_bounds(item)
        if rect is None:
            scroll = self.pattern(item, self.ui.ScrollItemPattern.Pattern)
            if scroll is not None:
                scroll.ScrollIntoView()
                time.sleep(0.2)
                rect = self.clickable_bounds(item)
        if rect is None and self.win.no_mouse:
            rect = self.wait(lambda: self.clickable_bounds(item), seconds=1.3)
        if rect is None:
            raise RuntimeError("微信控件已经离开可见区域。")
        self.win.click(int(rect.X + rect.Width / 2), int(rect.Y + rect.Height / 2), host)

    def weixin_window(self):
        process = next(
            (
                proc
                for proc in self.process.GetProcessesByName("Weixin")
                if proc.MainWindowHandle.ToInt64()
            ),
            None,
        )
        if process is None:
            raise RuntimeError("请先启动并登录电脑微信。")
        if process.MainModule.FileVersionInfo.FileVersion != WEIXIN_VERSION:
            raise RuntimeError(f"此脚本按电脑微信 {WEIXIN_VERSION} 的界面定位控件。")
        handle = int(process.MainWindowHandle.ToInt64())
        if self.win.no_mouse:
            if self.win.IsIconic(handle) or not self.win.IsWindowVisible(handle):
                self.win.ShowWindowAsync(handle, SW_SHOWNOACTIVATE)
            self.wait(
                lambda: handle
                if self.win.IsWindowVisible(handle) and not self.win.IsIconic(handle)
                else None,
                "微信主窗口未能恢复。",
                seconds=2.5,
            )
            return handle, self.root(handle)
        self.win.activate(handle)
        if self.win.foreground() != handle:
            taskbar = self.win.FindWindowW("Shell_TrayWnd", None)
            if taskbar:
                buttons = [
                    button
                    for button in self.elements(self.root(taskbar), self.types.Button)
                    if re.match(r"^微信(?:\s*-|\s*[（(]|$)", button.Current.Name or "")
                    and not button.Current.IsOffscreen
                ]
                if len(buttons) == 1 and self.win.foreground() != handle:
                    self.click(buttons[0], taskbar)
        self.wait(
            lambda: handle
            if self.win.foreground() == handle and not self.win.IsIconic(handle)
            else None,
            "微信主窗口未能切到前台。",
            seconds=2.5,
        )
        return handle, self.root(handle)

    def find_page(self, root, prefix, **query):
        for doc in self.elements(root, self.types.Document):
            if doc.Current.IsOffscreen:
                continue
            value = self.value(doc)
            if not value.casefold().startswith(prefix.casefold()):
                continue
            params = {key.casefold(): item.casefold() for key, item in parse_qsl(urlsplit(value).query)}
            if all(params.get(key.casefold()) == item.casefold() for key, item in query.items()):
                return doc
        return None

    def browser_hosts(self):
        pids = {
            int(proc.Id)
            for name in ("Weixin", "WeChatAppEx")
            for proc in self.process.GetProcessesByName(name)
        }
        foreground = self.win.foreground()
        handles = self.win.visible_windows(pids)
        if foreground in handles:
            handles.remove(foreground)
            handles.insert(0, foreground)
        return handles

    def browser_pages(self, prefix, **query):
        for handle in self.browser_hosts():
            page = self.find_page(self.root(handle), prefix, **query)
            if page is not None:
                yield handle, page

    def search_input(self, window):
        return self.find(window, self.element.AutomationIdProperty, SEARCH_INPUT_ID)

    def open_search(self, handle, window):
        if self.search_input(window) is not None:
            return
        if self.win.no_mouse:
            search = self.find(window, self.element.NameProperty, "搜一搜", self.types.Button)
            if search is not None:
                self.click(search, handle)
                self.wait(lambda: self.search_input(window), "找不到搜一搜的输入框。")
                return
        self.win.click_window_point(handle, 31, 255)
        time.sleep(0.65 if self.win.no_mouse else 0.4)
        search = (
            self.find(window, self.element.NameProperty, "搜一搜", self.types.Button)
            if self.win.no_mouse
            else None
        )
        if search is not None:
            self.click(search, handle)
        else:
            self.win.click_window_point(handle, 125, 200)
        self.wait(lambda: self.search_input(window), "找不到搜一搜的输入框。")

    def account_search_selected(self, window):
        field = self.search_input(window)
        return (field is not None and field.Current.HelpText == "搜索公众号"
                or self.find_page(window, SEARCH_PAGE, type="51") is not None)

    def account_cards(self, document):
        cards = [(button, button.Current.Name or "") for button in self.elements(document, self.types.Button)]
        return [(button, label) for button, label in cards
                if (description := ACCOUNT_DESCRIPTION.search(label))
                and not OTHER_SEARCH_RESULT.search(label[:description.start()])]

    def submit_search(self, handle, window, field, query):
        if self.win.no_mouse:
            value = self.pattern(field, self.ui.ValuePattern.Pattern)
            if value is None or value.Current.IsReadOnly:
                raise RuntimeError("微信搜索框暂时不支持直接输入。")
            value.SetValue(query)

            def search_action():
                button = self.find(window, self.element.NameProperty, "搜索", self.types.Button)
                return (
                    self.pattern(button, self.ui.InvokePattern.Pattern)
                    if button is not None
                    else None
                )

            invoke = self.wait(search_action, "微信搜索按钮未提供 UI Automation 调用。")
            invoke.Invoke()
            return
        try:
            field.SetFocus()
        except self.invocation_error:
            self.click(field, handle)
        if self.win.foreground() != handle:
            raise RuntimeError("微信窗口没有保持在前台。")
        self.win.enter_query(query)

    def matching_account_cards(self, page, query):
        cards = self.account_cards(page)
        prefix = query.casefold()
        return cards if any(label.casefold() == prefix or label.casefold().startswith(prefix + " ")
                            for _, label in cards) else []

    def search(self, query, *, reuse_exact=False):
        handle, window = self.weixin_window()
        if reuse_exact:
            current = self.find_page(window, SEARCH_PAGE)
            if current is not None:
                cards = self.matching_account_cards(current, query)
                if cards:
                    return handle, cards
        self.open_search(handle, window)

        def account_category():
            return self.find(window, self.element.NameProperty, "公众号", self.types.Button)

        if not self.account_search_selected(window):
            if account_category() is None:
                back = self.find(window, self.element.HelpTextProperty, "返回发现页")
                if back is not None:
                    self.click(back, handle)
                    time.sleep(0.3)
                    self.open_search(handle, window)
            if not self.account_search_selected(window):
                target = self.wait(lambda: self.search_input(window) if self.account_search_selected(window)
                                   else account_category(), "找不到公众号分类。")
                if target.Current.ControlType == self.types.Button:
                    self.click(target, handle)

        field = self.wait(lambda: self.search_input(window), "找不到公众号搜索框。")
        previous = self.find_page(window, SEARCH_PAGE, type="51")
        old_labels = [label for _, label in self.account_cards(previous)] if previous is not None else []
        self.submit_search(handle, window, field, query)
        sent = time.monotonic()

        def results():
            page = self.find_page(window, SEARCH_PAGE, type="51", query=query)
            if page is None and time.monotonic() - sent >= 2.5:
                # WeChat may return official-account cards on the general results page.
                general = self.find_page(window, SEARCH_PAGE, type="0", query=query)
                if general is not None:
                    cards = self.matching_account_cards(general, query)
                    if cards:
                        return handle, cards
            if page is None:
                return None
            cards = self.account_cards(page)
            if cards and ([label for _, label in cards] != old_labels or time.monotonic() - sent >= 2.5):
                return handle, cards
            if any(re.search(r"没有找到|暂无结果|未找到相关|没有相关结果", item.Current.Name or "")
                   for item in self.elements(page, self.types.Text)):
                return handle, []
            return None

        return self.wait(results, "公众号搜索结果没有加载完成。")

    def newest_card(self, profile, article_title=None):
        properties = self.element.ControlTypeProperty
        condition = self.ui.OrCondition(self.condition((properties, self.types.Text)),
                                        self.condition((properties, self.types.Button)))
        current_day, best = None, None
        wanted = normalized_text(article_title) if article_title else None
        for item in profile.FindAll(self.scope.Descendants, condition):
            label = (item.Current.Name or "").strip()
            if item.Current.ControlType == self.types.Text:
                current_day = published_day(label) or current_day
            elif current_day and item.Current.IsEnabled and label and label not in ("更多", "查看更多", "查看全部"):
                if wanted is not None and normalized_text(card_title(label)) != wanted:
                    continue
                if best is None or current_day > best[1]:
                    best = item, current_day
        return best

    def copy_link(self, host):
        window = self.root(host)
        sequence = self.win.GetClipboardSequenceNumber()
        more = self.wait(lambda: self.find(window, self.element.NameProperty, "更多", self.types.Button),
                         "找不到文章菜单。", seconds=1.8)
        self.click(more, host)
        copy = self.wait(lambda: self.find(window, self.element.NameProperty, "复制链接", self.types.MenuItem),
                         "文章菜单没有出现复制链接。", seconds=1.8)
        self.click(copy, host)

        def read_link():
            if self.win.GetClipboardSequenceNumber() != sequence:
                return public_article_url(self.clipboard.GetText().strip())
            return None

        return self.wait(read_link, "没有收到公众号文章的分享链接。", seconds=1.8)

    def article_text(self, document):
        body = self.find(document, self.element.AutomationIdProperty, "js_content", visible=False)
        if body is None:
            return None
        pattern = self.pattern(document, self.ui.TextPattern.Pattern)
        if pattern is not None:
            try:
                article_range = pattern.RangeFromChild(body)
                if article_range is not None:
                    content = article_range.GetText(-1).replace("\ufffc", "").strip()
                    if content:
                        return content
            except self.ui_errors:
                pass
        return "\n".join(item.Current.Name for item in self.elements(body, self.types.Text)
                         if (item.Current.Name or "").strip()) or None

    def article_publication(self, document, *, with_time):
        matcher = ARTICLE_TIME if with_time else ARTICLE_DATE
        for control_id in ("publish_time", "meta_content"):
            header = self.find(document, self.element.AutomationIdProperty, control_id, visible=False)
            if header is None:
                continue
            names = [unicodedata.normalize("NFKC", item.Current.Name or "").strip()
                     for item in (header, *self.elements(header, self.types.Text))]
            if control_id == "publish_time":
                split_text = " ".join(dict.fromkeys(name for name in names if name))
                precise = ARTICLE_TIME.match(split_text)
                if precise and (precise.end() == len(split_text) or split_text[precise.end()].isspace()):
                    return precise.group()
            value = next((name for name in names if matcher.fullmatch(name)), None)
            if value:
                return value
        if with_time:
            header = self.article_header_text(document)
            if header:
                return next((match.group() for match in ARTICLE_TIME.finditer(header)
                             if not header[match.end():match.end() + 1].isdigit()), None)
        return None

    def article_header_text(self, document):
        title = self.find(document, self.element.AutomationIdProperty, "activity-name", visible=False)
        body = self.find(document, self.element.AutomationIdProperty, "js_content", visible=False)
        if title is None or body is None:
            return None
        pattern = self.pattern(document, self.ui.TextPattern.Pattern)
        if pattern is None:
            return None
        start = pattern.RangeFromChild(title)
        end = pattern.RangeFromChild(body)
        points = self.text_endpoints
        if start is None or end is None or start.CompareEndpoints(points.End, end, points.Start) > 0:
            return None
        header = start.Clone()
        header.MoveEndpointByRange(points.End, end, points.Start)
        header.MoveEndpointByRange(points.Start, start, points.End)
        return unicodedata.normalize("NFKC", header.GetText(1024))

    def latest(self, query, subject, **selection):
        owned_tabs = []
        try:
            return self.read_latest(query, subject, owned_tabs, **selection)
        finally:
            self.close_tabs(owned_tabs)

    def read_latest(self, query, subject, owned_tabs, *, article_title=None, expected_url=None):
        search_host, cards = self.search(query, reuse_exact=True)
        prefix = query.casefold()
        matches = [
            button
            for button, label in cards
            if (label.casefold() == prefix or label.casefold().startswith(prefix + " "))
            and subject.casefold() in label.casefold()
        ]
        if not matches:
            raise RuntimeError("没有找到名称匹配的公众号。可先运行 search 查看候选。")
        if len(matches) > 1:
            raise RuntimeError("名称匹配到多个公众号。请补充认证主体关键词。")
        profile_host, profile = self.open_tab(
            lambda: self.click(matches[0], search_host),
            lambda: next(self.browser_pages(PROFILE_PAGE, showName=query), None),
            "公众号主页没有打开。",
            owned_tabs,
        )
        account_id = dict(parse_qsl(urlsplit(self.value(profile)).query)).get("userName", "")
        articles = self.wait(
            lambda: self.find(profile, self.element.NameProperty, "文章", self.types.TabItem),
            "公众号主页没有可见的文章标签。",
        )
        if not self.win.no_mouse and self.win.foreground() != profile_host:
            self.win.activate(profile_host)
        self.click(articles, profile_host)
        newest, card_day = self.wait(
            lambda: self.newest_card(profile, article_title),
            "没有读取到匹配的历史文章卡片。" if article_title else "没有读取到带发布日期的文章卡片。",
        )
        expected = card_title(newest.Current.Name)
        normalized_title = normalized_text(expected)
        normalized_account = normalized_text(query).casefold()
        before = {
            public_article_url(self.value(doc)) for _, doc in self.browser_pages(ARTICLE_PAGE)
        }
        opened = None

        def open_article():
            nonlocal opened
            opened = time.monotonic()
            self.click(newest, profile_host)

        def loaded_article():
            for host, doc in self.browser_pages(ARTICLE_PAGE):
                heading = self.find(
                    doc, self.element.AutomationIdProperty, "activity-name", visible=False
                )
                publisher = self.find(
                    doc, self.element.AutomationIdProperty, "js_name", visible=False
                )
                address = public_article_url(self.value(doc))
                title = (heading.Current.Name or "").strip() if heading is not None else ""
                new_address = address is not None and address not in before
                same_publisher = (
                    publisher is not None
                    and normalized_text(publisher.Current.Name or "").casefold()
                    == normalized_account
                )
                actual = normalized_text(title)
                same_title = bool(
                    actual
                    and (
                        actual == normalized_title
                        or len(actual) >= 4
                        and normalized_title.startswith(actual)
                    )
                )
                if same_title or (new_address and same_publisher):
                    return host, doc, title or expected
                if (
                    new_address
                    and not title
                    and publisher is None
                    and host == self.win.foreground()
                    and opened is not None
                    and time.monotonic() - opened >= 2.8
                ):
                    return host, doc, expected
            return None

        host, content, title = self.open_tab(
            open_article,
            loaded_article,
            "图文没有加载完成。",
            owned_tabs,
        )
        url = public_article_url(self.value(content))
        try:
            if (not self.win.no_mouse or not url or (expected_url and url != expected_url)
                ) and self.win.foreground() == host:
                url = self.copy_link(host) or url
        except (RuntimeError, *self.ui_errors):
            pass
        text = self.wait(lambda: self.article_text(content), seconds=5)
        published = self.wait(lambda: self.article_publication(content, with_time=True), seconds=3)
        if not published:
            published = self.article_publication(content, with_time=False)
        url = url or public_article_url(self.value(content))
        if not url and not text:
            raise RuntimeError("文章已打开，但未读取到链接或正文。")
        return dict(
            account=query,
            accountId=account_id,
            title=title,
            publishedAt=published or card_day.isoformat(),
            url=url,
            text=text,
        )

    def open_tab(self, click, locate, message, owned_tabs):
        before = {host: self.browser_tabs(host) for host in self.browser_hosts()}
        page = None
        try:
            click()
            page = self.wait(locate, message)
            return page
        finally:
            try:
                # A page can become available while an input error or a timeout unwinds.
                page = page or locate()
                if page:
                    host = page[0]
                    previous = before.get(host, ())
                    if previous is None:
                        print("微信页签归属未能确认。", file=sys.stderr)
                    else:
                        known = {target for target, _ in previous}

                        def owned_tab():
                            current = locate()
                            if current and current[0] == host:
                                return self.capture_new_tab(host, known)
                            return None

                        tab = self.wait(owned_tab, seconds=0.8)
                        if tab is not None:
                            owned_tabs.append(tab)
                        elif any(key not in known for key, _ in (self.browser_tabs(host) or ())):
                            print("微信页签归属未能确认。", file=sys.stderr)
            except self.ui_errors:
                print("微信页签归属未能确认。", file=sys.stderr)

    def tab_strip(self, host):
        if host and self.win.IsWindow(host):
            return self.find(self.root(host), self.element.ClassNameProperty, "FlueTabContainer")
        return None

    def tab_button(self, tab, label, *, visible=True):
        return self.find(tab, self.element.NameProperty, label, self.types.Button, visible=visible)

    def browser_tabs(self, host):
        strip = self.tab_strip(host)
        if strip is None:
            return None
        tabs = strip.FindAll(
            self.scope.Descendants, self.condition((self.element.ClassNameProperty, "Tab"))
        )
        return [(BrowserTab(host, tuple(tab.GetRuntimeId())), tab) for tab in tabs]

    def capture_new_tab(self, host, before):
        tabs = self.browser_tabs(host) or ()
        selected, menus = [], []
        for target, tab in tabs:
            selection = self.pattern(tab, self.ui.SelectionItemPattern.Pattern)
            if selection is not None and selection.Current.IsSelected:
                selected.append(target)
            elif self.tab_button(tab, "更多") is not None:
                menus.append(target)
        active = selected or menus
        if len(active) == 1:
            return active[0] if active[0] not in before else None
        added = [target for target, _ in tabs if target not in before]
        if not active and len(added) == 1 and self.win.foreground() == host:
            return added[0]
        return None

    def find_tab(self, target):
        tabs = self.browser_tabs(target.host) or ()
        return next((tab for key, tab in tabs if key == target), None)

    def close_tab(self, target):
        tab = self.find_tab(target)
        if tab is None:
            return not self.win.IsWindow(target.host) or self.tab_strip(target.host) is not None
        close = self.tab_button(tab, "关闭", visible=False)
        invoke = self.pattern(close, self.ui.InvokePattern.Pattern) if close is not None else None
        if invoke is None:
            return False
        invoke.Invoke()

        def closed():
            if not self.win.IsWindow(target.host):
                return target
            if self.tab_strip(target.host) is not None and self.find_tab(target) is None:
                return target
            return None

        return self.wait(closed, seconds=2.2) is not None

    def close_tabs(self, owned_tabs):
        incomplete = False
        for tab in dict.fromkeys(reversed(owned_tabs)):
            try:
                if not self.close_tab(tab):
                    incomplete = True
            except self.ui_errors:
                incomplete = True
        if incomplete:
            print("本次采集打开的微信页签未能全部关闭。", file=sys.stderr)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="搜索微信公众号或读取该账号最新文章，输出 JSON。")
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search", help="搜索公众号候选")
    search.add_argument("account", metavar="关键词")
    latest = commands.add_parser("latest", help="取最新文章并关闭微信页签")
    latest.add_argument("account", metavar="公众号名")
    latest.add_argument("subject", nargs="?", default="", metavar="认证主体")
    latest.add_argument("--article-title", help="只读取公众号主页上指定标题的文章")
    latest.add_argument("--expected-url", type=public_article_url, help="用于优先取得与存档一致的原文链接")
    for command in (search, latest):
        command.add_argument("--no-mouse", action="store_true", help="不移动鼠标或发送全局键鼠输入")
    args = parser.parse_args(argv)
    args.account = args.account.strip()
    if not args.account or any(unicodedata.category(char) == "Cc" for char in args.account):
        parser.error("请输入公众号名称或关键词。")
    return args


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    if sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8:
        print("此脚本需要 64 位 Windows Python。", file=sys.stderr)
        return 1
    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        print("无法初始化 Windows UI Automation 所需的 STA 线程。", file=sys.stderr)
        return 1
    try:
        automation = WeixinAutomation(no_mouse=args.no_mouse)
        with automation.exclusive():
            if args.command == "search":
                _, cards = automation.search(args.account)
                result = [label for _, label in cards]
            else:
                result = automation.latest(args.account, args.subject.strip(),
                                           article_title=args.article_title, expected_url=args.expected_url)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ImportError:
        print("请通过 uv run WeixinMp.py 运行，或先安装 pythonnet 3.2.1。", file=sys.stderr)
    except Exception as error:
        print(str(error).splitlines()[0], file=sys.stderr)
    finally:
        ole.CoUninitialize()
    return 1


if __name__ == "__main__":
    sys.exit(main())
