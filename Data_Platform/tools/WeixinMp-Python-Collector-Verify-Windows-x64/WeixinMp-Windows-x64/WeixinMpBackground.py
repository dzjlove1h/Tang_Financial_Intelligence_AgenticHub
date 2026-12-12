# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pythonnet==3.2.1", "comtypes==1.5.0", "cramjam==2.15.0"]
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
from pathlib import Path

from WeixinMp import WEIXIN_VERSION, published_day

REQUEST_TIMEOUT = 20


class Win32:
    """Read-only window discovery and monitoring for the running client."""

    def __init__(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        hwnd, boolean, dword = wintypes.HWND, wintypes.BOOL, wintypes.DWORD
        self.enum_proc = ctypes.WINFUNCTYPE(boolean, hwnd, wintypes.LPARAM)
        for name, result, arguments in (
            ("GetForegroundWindow", hwnd, ()),
            ("GetWindowThreadProcessId", dword, (hwnd, ctypes.POINTER(dword))),
            ("IsIconic", boolean, (hwnd,)),
            ("IsWindowVisible", boolean, (hwnd,)),
            ("EnumWindows", boolean, (self.enum_proc, wintypes.LPARAM)),
        ):
            function = getattr(user, name)
            function.restype = result
            function.argtypes = arguments
            setattr(self, name, function)
        self.enum_windows = self.EnumWindows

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


class WeixinAutomation:
    def __init__(self):
        from pythonnet import load

        load("netfx")
        import clr

        wpf = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "WPF"
        for assembly in ("WindowsBase", "UIAutomationTypes", "UIAutomationClient"):
            clr.AddReference(str(wpf / f"{assembly}.dll"))

        import System.Windows.Automation as automation
        from System import Array, IntPtr, InvalidOperationException
        from System.Diagnostics import Process
        from System.Runtime.InteropServices import ExternalException
        from System.Threading import AbandonedMutexException, Mutex

        self.ui = automation
        self.element = automation.AutomationElement
        self.types = automation.ControlType
        self.array = Array[automation.Condition]
        self.scope = automation.TreeScope
        self.int_ptr = IntPtr
        self.process = Process
        self.mutex = Mutex
        self.abandoned_mutex = AbandonedMutexException
        self.ui_errors = (
            automation.ElementNotAvailableException,
            ExternalException,
            InvalidOperationException,
        )
        self.win = Win32()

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
        return (
            self.ui.AndCondition(self.array(conditions)) if len(conditions) != 1 else conditions[0]
        )

    def find(self, root, key, value, kind=None, visible=True, children=False):
        properties = [(key, value)]
        if kind is not None:
            properties.append((self.element.ControlTypeProperty, kind))
        if visible:
            properties.append((self.element.IsOffscreenProperty, False))
        return root.FindFirst(
            self.scope.Children if children else self.scope.Descendants, self.condition(*properties)
        )

    def elements(self, root, kind):
        return root.FindAll(
            self.scope.Descendants, self.condition((self.element.ControlTypeProperty, kind))
        )

    @staticmethod
    def pattern(item, pattern_id):
        supported, pattern = item.TryGetCurrentPattern(pattern_id)
        return pattern if supported else None

    def value(self, item):
        pattern = self.pattern(item, self.ui.ValuePattern.Pattern)
        if pattern is None:
            return ""
        return pattern.Current.Value or ""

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
            # .NET reports MainWindowHandle=0 after closing to the notification area.
            clients = {int(p.Id): p for p in self.process.GetProcessesByName("Weixin")}
            hidden = []
            user = ctypes.WinDLL("user32")

            @self.win.enum_proc
            def visit(hwnd, _):
                pid = self.win.process_id(hwnd)
                if pid in clients and not self.win.IsWindowVisible(hwnd):
                    title = ctypes.create_unicode_buffer(64)
                    kind = ctypes.create_unicode_buffer(64)
                    user.GetWindowTextW(wintypes.HWND(hwnd), title, len(title))
                    user.GetClassNameW(wintypes.HWND(hwnd), kind, len(kind))
                    if title.value == "微信" and re.fullmatch(r"Qt\d+QWindowIcon", kind.value):
                        hidden.append((hwnd, clients[pid]))
                return True

            self.win.enum_windows(visit, 0)
            if len(hidden) != 1:
                raise RuntimeError("请先启动并登录电脑微信。")
            handle, process = hidden[0]
        else:
            handle = int(process.MainWindowHandle.ToInt64())
        if process.MainModule.FileVersionInfo.FileVersion != WEIXIN_VERSION:
            raise RuntimeError(f"此脚本按电脑微信 {WEIXIN_VERSION} 的界面定位控件。")
        return handle

    def newest_card(self, profile):
        properties = self.element.ControlTypeProperty
        condition = self.ui.OrCondition(
            self.condition((properties, self.types.Text)),
            self.condition((properties, self.types.Button)),
        )
        current_day, best = None, None
        for item in profile.FindAll(self.scope.Descendants, condition):
            label = (item.Current.Name or "").strip()
            if item.Current.ControlType == self.types.Text:
                current_day = published_day(label) or current_day
            elif (
                current_day
                and item.Current.IsEnabled
                and label
                and label not in ("更多", "查看更多", "查看全部")
            ):
                if best is None or current_day > best[1]:
                    best = item, current_day
        return best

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
        return (
            "\n".join(
                item.Current.Name
                for item in self.elements(body, self.types.Text)
                if (item.Current.Name or "").strip()
            )
            or None
        )


def parse_args(argv):
    parser = argparse.ArgumentParser(description="搜索微信公众号或读取该账号最新文章，输出 JSON。")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="只读检测后台搜索控件和可读取的页面数量")
    search = commands.add_parser("search", help="搜索公众号候选")
    search.add_argument("account", metavar="关键词")
    snapshot = commands.add_parser("snapshot", help="取微信最近主页快照的头条，不声明实时最新")
    snapshot.add_argument("account", metavar="公众号名")
    latest = commands.add_parser("latest", help="从微信主页或交叉核验过的主页索引读取最新文章")
    latest.add_argument("account", metavar="公众号名")
    latest.add_argument("subject", nargs="?", default="", metavar="认证主体")
    article = commands.add_parser("article", help="仅从已知公众号原文链接读取正文，不操作微信")
    article.add_argument("url")
    article.add_argument("--title")
    for command in (search, latest):
        command.add_argument(
            "--submit-search", action="store_true", help="允许主动写入搜一搜，微信可能获得焦点"
        )
    for command in (search, latest, snapshot):
        command.add_argument(
            "--no-mouse", action="store_true", help="直接调用微信控件，不移动鼠标指针"
        )
        command.add_argument(
            "--background", action="store_true", help="不主动恢复微信窗口，不使用全局输入或剪贴板"
        )
    args = parser.parse_args(argv)
    if args.command in ("article", "status"):
        return args
    if args.background and getattr(args, "submit_search", False):
        parser.error("严格后台模式不允许主动提交搜索。")
    args.background = not getattr(args, "submit_search", False)
    args.no_mouse = True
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
    if args.command == "article":
        from WeixinMpVerify import read_public_article

        result = read_public_article(args.url, args.title)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] == "readable" else 1
    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        print("无法初始化 Windows UI Automation 所需的 STA 线程。", file=sys.stderr)
        return 1
    try:
        automation = WeixinAutomation()
        with automation.exclusive():
            if args.command == "status":
                from WeixinMpRendered import status

                result = status(automation)
            else:
                from WeixinMpRendered import run

                result = run(automation, args)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ImportError:
        print(
            "请通过 uv run WeixinMpBackground.py 运行以安装后台依赖。",
            file=sys.stderr,
        )
    except Exception as error:
        print(str(error).splitlines()[0], file=sys.stderr)
    finally:
        ole.CoUninitialize()
    return 1


if __name__ == "__main__":
    sys.exit(main())
