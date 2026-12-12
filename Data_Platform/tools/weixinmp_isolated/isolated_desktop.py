"""Windows-only boundaries for the local WeChat collector. Never switch the input desktop."""

import ctypes
import os
import secrets
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import pywintypes
import win32api
import win32con as wc
import win32event
import win32gui as gui
import win32process as proc
import win32service as service
import win32ts

DESKTOP = "DataPlatformWeixinV3"
PROBE = DESKTOP + "Test"
CLIENTS = {"weixin.exe", "wechatappex.exe", "wechat.exe"}
SESSION = win32ts.ProcessIdToSessionId(os.getpid())


class Blocked(RuntimeError):
    """A public reason code. Never include window titles or other local identifiers."""


def client_ids() -> dict[int, str]:
    """Return current-session WeChat processes. Raise on enumeration failure."""
    processes = win32ts.WTSEnumerateProcesses(win32ts.WTS_CURRENT_SERVER_HANDLE, 1, 0)
    return {
        pid: name.lower()
        for session, pid, name, _ in processes
        if session == SESSION and name and name.lower() in CLIENTS
    }


def thread_desktop(tid=None):
    desktop = service.GetThreadDesktop(tid or win32api.GetCurrentThreadId())
    try:
        return service.GetUserObjectInformation(desktop, wc.UOI_NAME)
    finally:
        # This handle belongs to the thread.
        desktop.Detach()


def input_desktop():
    active = service.OpenInputDesktop(0, False, wc.DESKTOP_READOBJECTS)
    try:
        return service.GetUserObjectInformation(active, wc.UOI_NAME)
    finally:
        active.CloseDesktop()


def top_windows():
    desk = service.GetThreadDesktop(win32api.GetCurrentThreadId())
    try:
        win32api.SetLastError(0)
        return [int(h) for h in desk.EnumDesktopWindows()]
    except pywintypes.error as exc:
        if exc.winerror != 0:
            raise
        return []
    finally:
        desk.Detach()


def _owner(hwnd):
    try:
        return proc.GetWindowThreadProcessId(hwnd)[1]
    except pywintypes.error:
        return 0


def _desktop_clients(ids):
    return {h: _owner(h) for h in top_windows() if _owner(h) in ids}


def preflight() -> dict:
    """Report presence only. Do not identify or interact with the desktop user's windows."""
    ids = client_ids()
    windows = _desktop_clients(ids)
    return dict(
        client_processes=len(ids),
        client_on_work_desktop=bool(windows),
        visible_client_windows=sum(bool(gui.IsWindowVisible(h)) for h in windows),
    )


class WorkMonitor:
    """Observe the caller's desktop on the original thread while the isolated worker runs."""

    def __init__(self):
        self.work = thread_desktop()
        self.error = None
        self.child = 0
        self.stats = dict(
            samples=0,
            foreground_changes=0,
            window_changes=0,
            pointer_changes=0,
            wechat_foreground=False,
            client_popups=0,
            desktop_changes=0,
            foreground_events=0,
            show_events=0,
            all_new_visible_windows=0,
        )
        self.ids = client_ids()
        self.seen = set()

    def check(self):
        if self.error:
            raise Blocked(self.error)

    def _unexpected(self, hwnd, foreground):
        pid = _owner(hwnd)
        if not pid:
            return
        if pid not in self.ids:
            self.ids.update(client_ids())
        if pid not in self.ids and pid != self.child:
            return
        if foreground:
            self.stats["wechat_foreground"] = True
            self.error = "work_desktop_focus"
        elif hwnd not in self.seen:
            self.seen.add(hwnd)
            self.stats["client_popups"] += 1
            self.error = "work_desktop_popup"

    def sample(self):
        if input_desktop() != self.work:
            self.stats["desktop_changes"] += 1
            self.error = "input_desktop_changed"
        point = wintypes.POINT()
        if not ctypes.windll.user32.GetPhysicalCursorPos(ctypes.byref(point)):
            raise Blocked("monitor_failed")
        xy = point.x, point.y
        foreground = gui.GetForegroundWindow()
        visible = {h: bool(gui.IsIconic(h)) for h in top_windows() if gui.IsWindowVisible(h)}
        if not self.stats["samples"]:
            self.initial = {h: v for h, v in visible.items() if _owner(h) in self.ids}
            self.stats["client_windows_before"] = len(self.initial)
            self.stats["minimized_count_before"] = sum(self.initial.values())
        else:
            self.stats["pointer_changes"] += int(self.xy != xy)
            self.stats["foreground_changes"] += int(self.foreground != foreground)
            new = visible.keys() - self.visible.keys()
            self.stats["all_new_visible_windows"] += len(new)
            for hwnd in new:
                self._unexpected(hwnd, False)
        if foreground and (not self.stats["samples"] or foreground != self.foreground):
            self._unexpected(foreground, True)
        if self.stats["samples"] % 16 == 0:
            self.ids.update(client_ids())
        current = {
            h: v
            for h, v in visible.items()
            if (pid := _owner(h)) and (pid in self.ids or pid == self.child)
        }
        self.stats["client_windows_after"] = len(current)
        self.stats["minimized_count_after"] = sum(current.values())
        if current != self.initial:
            self.stats["window_changes"] += 1
            self.error = "work_desktop_window_changed"
        self.stats["samples"] += 1
        self.foreground, self.visible, self.xy = foreground, visible, xy

    @contextmanager
    def events(self):
        """Supplement sampling with foreground and top-level show notifications."""
        api = ctypes.WinDLL("user32", use_last_error=True)
        callback = ctypes.WINFUNCTYPE(
            None,
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.HWND,
            wintypes.LONG,
            wintypes.LONG,
            wintypes.DWORD,
            wintypes.DWORD,
        )

        @callback
        def handle(_, event, hwnd, obj, child, tid, stamp):
            try:
                if not hwnd or obj != 0 or child != 0:
                    return
                if not gui.IsWindow(hwnd):
                    self.stats["expired_events"] = self.stats.get("expired_events", 0) + 1
                    return
                if hwnd not in top_windows():
                    return
                if event == wc.EVENT_SYSTEM_FOREGROUND:
                    self.stats["foreground_events"] += 1
                    self._unexpected(hwnd, True)
                elif gui.GetAncestor(hwnd, wc.GA_ROOT) == hwnd:
                    self.stats["show_events"] += 1
                    self._unexpected(hwnd, False)
            except pywintypes.error as exc:
                if exc.winerror == 1400 and not gui.IsWindow(hwnd):
                    self.stats["expired_events"] = self.stats.get("expired_events", 0) + 1
                else:
                    self.error = "monitor_failed"
            except Exception:
                self.error = "monitor_failed"

        hook = api.SetWinEventHook
        hook.argtypes = (
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
            callback,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
        )
        hook.restype = wintypes.HANDLE
        api.UnhookWinEvent.argtypes = (wintypes.HANDLE,)
        hooks = []
        try:
            for event in (wc.EVENT_SYSTEM_FOREGROUND, wc.EVENT_OBJECT_SHOW):
                token = hook(event, event, None, handle, 0, 0, 0)
                if not token:
                    raise Blocked("monitor_failed")
                hooks.append(token)
            self.sample()
            yield
        finally:
            for token in hooks:
                api.UnhookWinEvent(token)

    def run(self, work, *, probe=False):
        """Run on a private desktop, draining event messages even during blocking HTTP calls."""
        with self.events():
            self.check()
            future = Future()
            desk = PrivateDesktop(self, probe)

            def worker():
                try:
                    desk.attach()
                    future.set_result(work(desk))
                except BaseException as exc:
                    future.set_exception(exc)

            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            deadline = time.monotonic() + 150
            settle = None
            while True:
                try:
                    gui.PumpWaitingMessages()
                    self.sample()
                except Exception:
                    self.error = "monitor_failed"
                now = time.monotonic()
                if future.done():
                    settle = settle or now + 0.65
                    if now >= settle:
                        break
                if now >= deadline:
                    self.error = self.error or "isolated_timeout"
                    break
                if thread.is_alive():
                    thread.join(0.012)
                else:
                    time.sleep(0.012)
            # UI Automation can own hidden COM windows until this disposable thread exits.
            thread.join(1)
            if not thread.is_alive():
                desk.close()
            self.check()
            return future.result()


class PrivateDesktop:
    """Only the worker thread joins this desktop. Never give it SWITCHDESKTOP access."""

    def __init__(self, monitor, probe):
        self.monitor = monitor
        self.probe = probe
        self.name = PROBE if probe else DESKTOP
        self.token = secrets.token_hex(16) if probe else ""

        self.handle = None

    def attach(self):
        rights = wc.DESKTOP_CREATEWINDOW | wc.DESKTOP_CREATEMENU | wc.DESKTOP_ENUMERATE
        self.handle = service.CreateDesktop(
            self.name, 0, rights | wc.DESKTOP_READOBJECTS | wc.DESKTOP_WRITEOBJECTS, None
        )
        self.handle.SetThreadDesktop()
        self.check()

    def close(self):
        if self.handle is not None:
            self.handle.CloseDesktop()

    def check(self):
        self.monitor.check()
        if (
            self.name == self.monitor.work
            or thread_desktop() != self.name
            or input_desktop() != self.monitor.work
        ):
            raise Blocked("desktop_not_isolated")

    def require_window(self, hwnd):
        self.check()
        tid, pid = proc.GetWindowThreadProcessId(hwnd)
        if not tid or gui.GetAncestor(hwnd, wc.GA_ROOT) not in top_windows():
            raise Blocked("cross_desktop_target")
        if self.probe:
            if pid != self.monitor.child:
                raise Blocked("unexpected_test_window")
        elif pid not in client_ids():
            raise Blocked("unexpected_client_window")

    def private_clients(self):
        self.check()
        return _desktop_clients(client_ids())

    def _launch(self, executable, command):
        self.check()
        info = proc.STARTUPINFO()
        info.lpDesktop = "WinSta0\\" + self.name
        process, thread, pid, _ = proc.CreateProcess(
            str(executable),
            subprocess.list2cmdline(command),
            None,
            None,
            False,
            proc.CREATE_NO_WINDOW,
            {**os.environ, "DP_PROBE_TOKEN": self.token} if self.probe else None,
            str(executable.parent),
            info,
        )
        thread.Close()
        self.monitor.child = pid
        return process

    def launch_probe(self):
        if not self.probe:
            raise Blocked("desktop_not_isolated")
        exe = Path(sys.executable)
        command = [str(exe)]
        if not getattr(sys, "frozen", False):
            command.extend(("-X", "utf8", str(Path(__file__).with_name("weixinmp_v3.py"))))
        return self._launch(exe, [*command, "_test_window"])

    def launch_client(self, exe):
        if self.probe or client_ids():
            raise Blocked("existing_client")
        _verify_client(exe)
        if client_ids():
            raise Blocked("existing_client")
        self._launch(exe, [str(exe)]).Close()


def _verify_client(exe):
    from WeixinMp import WEIXIN_VERSION

    if not exe.is_file() or exe.name.lower() != "weixin.exe" or not exe.is_absolute():
        raise Blocked("client_path_required")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    # No code or launch flags are accepted from the user. Pass the file path as data.
    check = r"""
    $p = $env:DP_WEIXIN_PATH
    $sig = Get-AuthenticodeSignature -LiteralPath $p
    $info = (Get-Item -LiteralPath $p).VersionInfo
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notlike 'CN=Tencent Technology (Shenzhen) Company Limited,*' -or $info.ProductName -ne 'Weixin' -or $info.FileVersion -ne $env:DP_WEIXIN_VERSION) { exit 1 }
    """
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    result = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", check],
        env={**env, "DP_WEIXIN_PATH": str(exe), "DP_WEIXIN_VERSION": WEIXIN_VERSION},
        capture_output=True,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode != 0:
        raise Blocked("client_signature_or_version")


@contextmanager
def exclusive():
    """Serialize desktop actions with both pre-existing collectors."""
    mutex = win32event.CreateMutex(None, False, r"Local\WeixinMp-InteractiveSearch")
    acquired = win32event.WaitForSingleObject(mutex, 0) in (0, 0x80)
    try:
        if not acquired:
            raise Blocked("weixinmp_busy")
        yield
    finally:
        if acquired:
            win32event.ReleaseMutex(mutex)
        mutex.Close()
