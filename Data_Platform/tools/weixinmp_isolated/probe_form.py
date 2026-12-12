"""A private desktop test fixture. Uses only a Win32 EDIT, two BUTTONs and a label."""

import os
import time

import win32api
import win32con as wc
import win32gui as gui
from isolated_desktop import PROBE, Blocked, input_desktop, thread_desktop
from WeixinMpProfile import read_profiles

CLASS = "DataPlatformV3TestForm"
FIELD, SUBMIT, RESULT, PROFILE = 101, 102, 103, 104


def run_test_window() -> None:
    """Test process entry point. Refuse to create anything on the input desktop."""
    token = os.environ.get("DP_PROBE_TOKEN")
    if not token or thread_desktop() != PROBE or input_desktop() == PROBE:
        raise Blocked("test_desktop_required")
    module = win32api.GetModuleHandle(None)
    controls = {}
    profile = None

    def add(parent, key, kind, title, y):
        controls[key] = gui.CreateWindow(
            kind,
            title,
            wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_TABSTOP,
            12,
            y,
            530,
            35,
            parent,
            key,
            module,
            None,
        )

    def message(hwnd, msg, wparam, lparam):
        nonlocal profile
        if msg == wc.WM_COMMAND:
            key = win32api.LOWORD(wparam)
            if key == SUBMIT and not controls.get(RESULT):
                name = gui.GetWindowText(controls[FIELD])
                profile = read_profiles({name}).get(name)
                label = name + " 公众号 账号描述: 本机测试" if profile else "未找到同名记录"
                add(hwnd, RESULT, "BUTTON", label, 108)
            if key == RESULT and profile and not controls.get(PROFILE):
                add(hwnd, PROFILE, "STATIC", profile["AccountInfo"]["UserName"], 157)
            return 0
        if msg == wc.WM_CLOSE:
            gui.DestroyWindow(hwnd)
            return 0
        return gui.DefWindowProc(hwnd, msg, wparam, lparam)

    cls = gui.WNDCLASS()
    cls.hInstance = module
    cls.lpszClassName = CLASS
    cls.lpfnWndProc = message
    gui.RegisterClass(cls)
    hwnd = gui.CreateWindow(
        CLASS, token, wc.WS_OVERLAPPEDWINDOW, 10, 10, 600, 260, 0, 0, module, None
    )
    try:
        add(hwnd, FIELD, "EDIT", "", 12)
        add(hwnd, SUBMIT, "BUTTON", "搜索", 60)
        if input_desktop() == PROBE:
            raise Blocked("test_desktop_required")
        gui.ShowWindow(hwnd, wc.SW_SHOWNOACTIVATE)
        until = time.monotonic() + 35
        while gui.IsWindow(hwnd) and time.monotonic() < until:
            gui.PumpWaitingMessages()
            time.sleep(0.008)
    finally:
        if gui.IsWindow(hwnd):
            gui.DestroyWindow(hwnd)
        gui.UnregisterClass(CLASS, module)
