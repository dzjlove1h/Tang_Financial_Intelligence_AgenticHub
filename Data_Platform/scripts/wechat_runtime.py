"""Own a short-lived, read-only Compose workspace for serial WeChat jobs."""

import logging
import os
import re
import subprocess
import sys
import time
from functools import cache
from pathlib import Path

if __package__:
    from .collector_timing import TIMING_ENV
else:
    from collector_timing import TIMING_ENV

ROOT = Path(__file__).resolve().parents[1]
LIFETIME_SECONDS = 1800
IDLE_SECONDS = 60
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
log = logging.getLogger(__name__)
V1_PYTHON_ENV = "DP_WORKER_WECHAT_PYTHON"


@cache
def v1_python() -> str | None:
    """Resolve an offline x64 interpreter once, without importing WeChat or starting UIA."""
    if os.environ.get("DP_WEIXINMP_V1_RUNTIME") == "exe":
        return None
    try:
        probe = subprocess.run(
            [
                "uv",
                "run",
                "--offline",
                "--python",
                "3.12",
                "scripts/weixinmp_fast.py",
                "--probe",
            ],
            cwd=ROOT,
            capture_output=True,
            timeout=5,
            check=True,
        )
        path = Path(probe.stdout.decode())
        if path.is_absolute() and path.is_file():
            return str(path)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    log.info("Offline v1 Python unavailable, using the bundled no-mouse program")
    return None


def compose_command(*, reader: bool) -> list[str]:
    """Build the original isolated pipeline environment. Fail closed on an invalid CA file."""
    args = [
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
    if reader and sys.platform == "win32":
        configured = os.environ.get("DP_WECHAT_CA_FILE")
        cert = Path(configured) if configured else ROOT / ".local" / "wechat-ca.pem"
        if configured or cert.is_file():
            if not cert.is_file():
                raise ValueError("invalid_ca_file")
            args.extend(
                [
                    "-v",
                    f"{cert.resolve(strict=True)}:/tmp/reader-ca.pem:ro",
                    "-e",
                    "SSL_CERT_FILE=/tmp/reader-ca.pem",
                ]
            )
    return args


class WechatRuntime:
    """Reuse only the container, never a database transaction, export or desktop session."""

    def __init__(self) -> None:
        self.container_id = ""
        self.expires = self.idle_since = 0.0

    def acquire(self, timeout: int) -> str:
        """Return our own container ID or fail before a desktop command is started."""
        if self.container_id and time.monotonic() + timeout + 30 >= self.expires:
            self.close()
        if not self.container_id:
            started = time.monotonic()
            # The bounded lifetime also reaps the workspace after a killed host worker.
            lifetime = max(LIFETIME_SECONDS, timeout + 120)
            result = subprocess.run(
                [*compose_command(reader=True), "-d", "api", "sleep", str(lifetime)],
                cwd=ROOT,
                capture_output=True,
                check=True,
                timeout=min(120, timeout),
                env={**os.environ, TIMING_ENV: "1"},
            )
            identifier = result.stdout.decode("ascii").strip()
            if not CONTAINER_ID.fullmatch(identifier):
                raise ValueError("invalid_wechat_runtime")
            self.container_id = identifier
            self.expires = started + lifetime
        return self.container_id

    def release(self, *, discard: bool = False) -> None:
        """Restart only on the next lease after a broken transport or interrupted job."""
        if discard:
            self.close()
        else:
            self.idle_since = time.monotonic()

    def expire_idle(self) -> None:
        """Avoid retaining a workspace between batches."""
        if self.container_id and time.monotonic() - self.idle_since >= IDLE_SECONDS:
            self.close()

    def close(self) -> None:
        """Stop only this worker's container. Compose --rm and the lifetime bound handle exit."""
        if not self.container_id:
            return
        identifier, self.container_id = self.container_id, ""
        try:
            subprocess.run(
                ["docker", "stop", "-t", "1", identifier],
                capture_output=True,
                check=True,
                timeout=10,
            )
        except (subprocess.SubprocessError, OSError):
            log.warning("WeChat workspace cleanup deferred to automatic expiry")
