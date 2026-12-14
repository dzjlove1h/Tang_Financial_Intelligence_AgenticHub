"""Private, bounded stdio between the host and a database helper. No HTTP service."""

import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

if __package__:
    from .collector_timing import TIMING_ENV
else:
    from collector_timing import TIMING_ENV

ROOT = Path(__file__).resolve().parents[1]


def helper_command() -> list[str]:
    """Mount the live project read-only for a private command with no service ports."""
    return [
        "docker",
        "compose",
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "-e",
        TIMING_ENV,
        "-v",
        f"{ROOT}:/workspace:ro",
        "-w",
        "/workspace",
    ]


class CollectorStore:
    """Keep database helpers warm over private stdin/stdout. No API port is published."""

    module: str
    command = staticmethod(helper_command)

    def __enter__(self):
        self.lock = threading.Lock()
        self.writes = threading.Lock()
        self.seq = 0
        self.responses = {}
        self.process = subprocess.Popen(
            [
                *self.command(),
                "collector-store",
                "python",
                "-u",
                "-m",
                self.module,
            ],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.reader = threading.Thread(target=self._listen, daemon=True)
        self.reader.start()
        return self

    def _listen(self) -> None:
        try:
            for line in self.process.stdout:
                seq, result = json.loads(line)
                with self.lock:
                    reply = self.responses.get(seq)
                    if reply:
                        reply.set_result(result)
        finally:
            with self.lock:
                for reply in self.responses.values():
                    if not reply.done():
                        reply.set_exception(RuntimeError("collector_store_closed"))

    def call(self, op: str, **params) -> dict:
        """Send one private request and await its matching reply or a bounded timeout."""
        with self.lock:
            self.seq += 1
            seq = self.seq
            result = self.responses[seq] = Future()
        try:
            data = json.dumps(dict(op=op, seq=seq, **params), ensure_ascii=False).encode()
            with self.writes:
                self.process.stdin.write(data + b"\n")
                self.process.stdin.flush()
            reply = result.result(timeout=600 if op == "archive" else 90)
            if reply.get("error"):
                raise RuntimeError(reply["error"])
            return reply
        finally:
            with self.lock:
                self.responses.pop(seq, None)

    def __exit__(self, *exc):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join(timeout=3)
        self.process.stdout.close()


def report_attempt(store: CollectorStore, payload: dict) -> dict:
    """Retry a lost acknowledgement without executing the collector again. Raise after 3 sends."""
    for delay in (1, 2):
        try:
            return store.call("complete", payload=payload)
        except (TimeoutError, RuntimeError, OSError):
            time.sleep(delay)
    return store.call("complete", payload=payload)


def serve(dispatch: Callable[[dict], dict], *, namespace: str) -> None:
    """Handle concurrent, bounded host requests without opening a network listener."""
    import psycopg2

    output = threading.Lock()

    def respond(req: dict) -> None:
        try:
            result = dispatch(req)
        except ValueError as exc:
            code = str(exc)
            result = {
                "error": code
                if code.isascii() and code.isidentifier() and len(code) <= 64
                else f"invalid_{namespace}_data"
            }
        except psycopg2.Error:
            result = {"error": f"{namespace}_db_error"}
        except Exception as exc:
            result = {"error": namespace + "_" + type(exc).__name__[:48]}
        with output:
            print(json.dumps([req["seq"], result], default=str), flush=True)

    with ThreadPoolExecutor(max_workers=5) as pool:
        for line in sys.stdin.buffer:
            pool.submit(respond, json.loads(line))
