"""Host-side bridge to a dedicated visible browser, without access to platform credentials."""

import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from scripts.wechat_response import MAX_PAGE, public_link, validate_page

ROOT = Path(__file__).resolve().parents[1]
BROWSER_ENV = {
    "ALLUSERSPROFILE",
    "APPDATA",
    "COMMONPROGRAMFILES",
    "COMMONPROGRAMFILES(X86)",
    "COMSPEC",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "PATH",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMW6432",
    "SYSTEMDRIVE",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERDOMAIN",
    "USERNAME",
    "USERPROFILE",
    "WINDIR",
    "HOME",
    "LANG",
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "PLAYWRIGHT_BROWSERS_PATH",
}


class ArticleBrowser:
    """Start lazily on an explicit challenge. Reuse only within this bounded batch."""

    def __init__(self) -> None:
        self.child = None

    def _start(self) -> subprocess.Popen:
        configured = os.getenv("DP_WECHAT_BROWSER_PYTHON")
        python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if configured:
            python = Path(configured)
        if not python.is_absolute() or not python.is_file():
            raise ValueError("browser_runtime_unavailable")
        env = {k: v for k, v in os.environ.items() if k.upper() in BROWSER_ENV}
        try:
            return subprocess.Popen(
                [str(python), "-X", "utf8", "-m", "scripts.wechat_browser_document"],
                cwd=ROOT,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise ValueError("browser_runtime_unavailable") from exc

    def close(self) -> None:
        """End this batch only, allowing the browser runtime to clean up its temporary context."""
        child, self.child = self.child, None
        if child is None:
            return
        try:
            child.stdin.close()
            child.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            child.kill()
            child.wait()
        finally:
            child.stdout.close()

    def read(self, url: str, seconds: int, notify: Callable[[str], None]) -> str:
        """Wait for a public page, returning its UTF-8 HTML or a redacted ValueError."""
        request = json.dumps(dict(url=public_link(url), timeout=seconds)).encode() + b"\n"
        if self.child is None:
            self.child = self._start()
        child = self.child
        watchdog = threading.Timer(seconds + 45, child.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            child.stdin.write(request)
            child.stdin.flush()
            while True:
                message = json.loads(child.stdout.readline(2048))
                if message["event"] == "verification_waiting":
                    notify("verification_waiting")
                    continue
                if message["event"] == "failed":
                    code = message["error"]
                    if re.fullmatch("[a-z][a-z0-9_]{1,63}", code):
                        raise ValueError(code)
                if message["event"] != "article_received" or not 0 < message["size"] <= MAX_PAGE:
                    raise ValueError("browser_invalid_reply")
                data = child.stdout.read(message["size"])
                if len(data) != message["size"]:
                    raise ValueError("browser_truncated_reply")
                page = data.decode("utf-8")
                validate_page(page)
                return page
        except (KeyError, TypeError, OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("browser_disconnected") from exc
        finally:
            watchdog.cancel()


def progress(event: str, content_id: str | None) -> None:
    """Report the state only. Never print a challenge URL, HTML or browser credentials."""
    print(json.dumps(dict(event=event, content_id=content_id)), file=sys.stderr, flush=True)
