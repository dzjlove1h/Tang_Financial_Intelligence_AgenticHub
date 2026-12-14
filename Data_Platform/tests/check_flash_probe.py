"""Timed, single-page comparator for the 015.3 acceptance run. Never runs a second writer."""

import hashlib
import json
import logging
import os
import signal
import time
from pathlib import Path

from app.flash.adapters import ADAPTERS, Reader
from app.flash.worker import Worker

REFERENCE_SHA256 = "7a358ae4c1213aa4801b54273ab68564dbe0dbda8240860895093c624015b2bb"


class MeasuredReader(Reader):
    """Optionally observe the original extractor in the same tab, with a hard deadline."""

    def open(self) -> None:
        """Navigate with the production guards. A missing probe must not interrupt collection."""
        super().open()
        self.probe = None
        self.sample_after = 0
        try:
            until = int(os.environ["FLASH_COMPARE_UNTIL"])
            if not 0 < until - time.time() <= 4800:
                return
            reference = Path("/srv/extract.js").read_bytes()
            if hashlib.sha256(reference).hexdigest() != REFERENCE_SHA256:
                raise ValueError("unexpected reference")
            code = Path(__file__).with_name("flash_probe.js").read_text(encoding="utf-8")
            self.probe = self.page.evaluate_handle(
                code.replace("__REFERENCE_READER__", reference.decode()),
                [self.platform, ADAPTERS[self.platform].selector, until * 1000],
            )
        except Exception as exc:
            logging.warning("probe unavailable: %s", type(exc).__name__)

    def read(self, snapshot: bool = False, *, wait_ms: int = 0) -> list[dict]:
        """Pass through normal results. Export only anonymous comparison data on idle reads."""
        groups = super().read(snapshot, wait_ms=wait_ms)
        if not groups and self.probe is not None and time.monotonic() >= self.sample_after:
            self.sample_after = time.monotonic() + 5
            try:
                metrics = self.probe.evaluate("read => read()")
                for record in metrics["rows"]:
                    entry = record.pop("row")
                    digest = json.dumps(
                        [entry[k] for k in ("clock", "title", "body", "important_hint", "link")],
                        ensure_ascii=False,
                    )
                    record["fingerprint"] = hashlib.sha256(digest.encode()).hexdigest()
                if metrics["closed"]:
                    self.probe.dispose()
                    self.probe = None
                print("PROBE", json.dumps(metrics, separators=(",", ":")), flush=True)
            except Exception as exc:
                logging.warning("probe stopped: %s", type(exc).__name__)
                self.probe = None
        return groups


def main() -> None:
    """Use the real worker lease, storage, settings and termination semantics during the test."""
    import sys

    logging.basicConfig(level=os.getenv("DP_FLASH_LOG_LEVEL", "INFO"))
    worker = Worker(
        os.environ["DP_FLASH_ORG_ID"],
        sys.argv[1],
        Path(os.environ["DP_FLASH_SPOOL"]),
        MeasuredReader,
    )
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: worker.stop.set())
    worker.serve()


if __name__ == "__main__":
    main()
