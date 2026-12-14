"""Reproduce browser head-of-line blocking with a local timeline and a delayed consumer."""

import json
import math
import statistics
import tempfile
import threading
import time
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from app.flash.adapters import Reader
from app.flash.capture import Capture
from app.flash.models import Options, utc
from app.flash.worker import Worker
from tests.check_flash import Local, _card

STALL_SECONDS = 10
MESSAGES = 10


def _sample(url: str, directory: Path, independent: bool) -> dict:
    class Timeline(Reader):
        def open(self):
            self.target = url
            super().open()
            self.page.evaluate(
                """cards => cards.forEach((html, i) => setTimeout(() => {
                  document.querySelector("main").insertAdjacentHTML("afterbegin", html)
                }, 500 * (i + 1)))""",
                [_card("cls", f"10:00:{i:02}", "fixture", i) for i in range(1, MESSAGES + 1)],
            )

    worker = Worker(str(uuid4()), "cls", directory)
    worker.options = Options(poll_ms=75)
    browser = Timeline("cls", worker.options)
    owner = Capture(browser, worker._spool, lambda: worker.options) if independent else browser
    waits = []
    pending = []
    buffered = 0
    try:
        owner.open()
        deadline = time.monotonic() + 40
        while len(waits) < MESSAGES:
            if time.monotonic() > deadline:
                raise TimeoutError("Synthetic timeline stalled")
            if independent:
                result = owner.receive(0.2)
                if result:
                    pending.append(result)
            else:
                # The serial consumer can only poll again after its current write finishes.
                for batch in browser.read():
                    batch["received_at"] = utc().isoformat()
                    path = worker._spool(batch)
                    browser.ack(batch["seq"])
                    pending.append((batch, path))
                if not pending:
                    time.sleep(worker.options.poll_ms / 1000)
            while pending:
                batch, path = pending.pop(0)
                if batch["baseline"]:
                    time.sleep(STALL_SECONDS)
                    buffered = sum(
                        len(json.loads(file.read_text(encoding="utf-8"))["entries"])
                        for file in worker.path.glob("*.json")
                        if file != path
                    )
                else:
                    taken = datetime.fromisoformat(batch["received_at"]).timestamp() * 1000
                    waits.extend([taken - batch["seen_ms"]] * len(batch["entries"]))
                path.unlink()
    finally:
        owner.close()
    assert len(waits) == MESSAGES
    return {
        "mode": "independent" if independent else "serial",
        "count": len(waits),
        "spooled_before_release": buffered,
        "mean_capture_ms": round(statistics.mean(waits), 2),
        "p95_capture_ms": round(sorted(waits)[math.ceil(len(waits) * 0.95) - 1], 2),
        "max_capture_ms": round(max(waits), 2),
    }


def main() -> None:
    """Measure DOM-to-T1 only. No database, external traffic or source credentials."""
    Local.markup = '<main class="f-l w-894">' + _card("cls", "10:00:00", "base", 0) + "</main>"
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Local) as server,
        tempfile.TemporaryDirectory() as temp,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/test"
            serial = _sample(url, Path(temp), False)
            parallel = _sample(url, Path(temp), True)
            print(json.dumps([serial, parallel]))
            assert serial["spooled_before_release"] == 0
            assert parallel["spooled_before_release"] == MESSAGES
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
