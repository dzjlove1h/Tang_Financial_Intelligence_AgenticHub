"""Keep the local manual-batch queue ready. Never dispatch a schedule or unrelated single job."""

import argparse
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from uuid import uuid4

from scripts import run_collectors, run_wechat_links
from scripts.collector_timing import NS_PER_MS
from scripts.collector_transport import ROOT, CollectorStore, report_attempt
from scripts.wechat_runtime import WechatRuntime, v1_python

log = logging.getLogger(__name__)


class BatchStore(CollectorStore):
    """Use a separate database helper so archiving cannot block heartbeats."""

    module = "scripts.collection_batch_store"


def capabilities(platforms: list[str]) -> list[str]:
    """Advertise only supported modes. Never replace a requested V2 run with V1."""
    modes = set(platforms) - {"wechat"}
    if "wechat" in platforms and sys.platform == "win32":
        modes.add("weixinmp_v2")
        if v1_python():
            modes.add("weixinmp_v1")
    return sorted(modes)


def _drain(store: BatchStore, group: dict, root: Path) -> None:
    platform, ids = group["platform"], group["ids"]
    if group["collector_type"] == "weixinmp_v1":
        run_wechat_links.run(ids)
        return
    workspace = WechatRuntime()
    try:
        while ids:
            job = store.call("claim", platform=platform, ids=ids)["job"]
            if not job:
                return
            if (
                job["batch_id"] != group["batch_id"]
                or job["id"] not in ids
                or job["collector_type"] != group["collector_type"]
            ):
                raise RuntimeError("unexpected_batch_job")
            started = time.perf_counter_ns()
            try:
                errors, durations, quality = run_collectors.execute(
                    job, root, workspace=workspace if platform == "wechat" else None
                )
            except Exception as exc:
                log.error("Batch job %s failed: %s", job["id"], type(exc).__name__)
                errors = [run_collectors.failure("worker", "collector_execution_failed")]
                durations, quality = {}, None
            payload = {
                "job_id": job["id"],
                "attempt": job["attempt"],
                "collector_type": job["collector_type"],
                "execution_ms": (time.perf_counter_ns() - started) // NS_PER_MS,
                "errors": errors,
                "stage_durations_ms": durations,
                "quality": quality,
            }
            saved = report_attempt(store, payload)
            ids.remove(job["id"])
            log.info("Batch job %s attempt %s %s", job["id"], job["attempt"], saved["status"])
    finally:
        workspace.close()


def consume(store: BatchStore, modes: list[str], root: Path, stop: Event) -> None:
    """Poll while connected, drain independent platforms concurrently and let leases recover on loss."""
    worker_id = str(uuid4())
    active = {}
    with ThreadPoolExecutor(max_workers=len(run_collectors.PLATFORMS)) as pool:
        try:
            while not stop.is_set():
                for platform, task in list(active.items()):
                    if task.done():
                        del active[platform]
                        try:
                            task.result()
                        except Exception as error:
                            log.error("Batch runner %s stopped: %s", platform, type(error).__name__)
                result = store.call(
                    "poll", worker_id=worker_id, capabilities=modes, busy=list(active)
                )
                for group in result["groups"]:
                    active[group["platform"]] = pool.submit(_drain, store, group, root)
                stop.wait(1)
        finally:
            store.call("disconnect", worker_id=worker_id)


def main() -> None:
    """Run a reconnecting Windows worker. Fail fast if no requested mode is available."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", action="append", choices=run_collectors.PLATFORMS)
    parser.add_argument("--output", type=Path, default=ROOT / ".local/collectors")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    modes = capabilities(args.platform or list(run_collectors.PLATFORMS))
    if not modes:
        parser.error("No supported batch collector on this host")
    log.info("Batch capabilities %s", ",".join(modes))
    stop = Event()
    try:
        while not stop.is_set():
            try:
                with BatchStore() as store:
                    consume(store, modes, args.output.resolve(), stop)
            except (OSError, RuntimeError, TimeoutError) as error:
                log.error("Batch store unavailable: %s", type(error).__name__)
                stop.wait(5)
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()
