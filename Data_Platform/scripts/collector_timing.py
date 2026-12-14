"""Emit and collect elapsed times across the host and collector containers."""

import os
import sys
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from time import perf_counter_ns

TIMING_ENV = "DP_COLLECTOR_TIMING"
PREFIX = b"DP_STAGE_NS "
STAGES = {b"discovery", b"detail", b"ingestion", b"archive"}
WECHAT_STAGES = {
    b"wechat_describe",
    b"wechat_search",
    b"wechat_profile",
    b"wechat_article",
    b"wechat_body",
    b"wechat_card",
    b"wechat_close",
}
NS_PER_MS = 1_000_000


@contextmanager
def measure_stage(stage: str) -> Iterator[None]:
    """Report wall time for the stage, including failures that return control to Python."""
    if os.getenv(TIMING_ENV) != "1":
        yield
        return
    started = perf_counter_ns()
    try:
        yield
    finally:
        print(
            f"{PREFIX.decode()}{stage} {perf_counter_ns() - started}", file=sys.stderr, flush=True
        )


def timing_lines(
    stderr: bytes, *, stages: set[bytes] = STAGES
) -> Iterator[tuple[bytes, bytes, int]]:
    """Recognize timing records without forwarding other collector diagnostics."""
    for line in stderr.splitlines():
        if line.startswith(PREFIX):
            stage, _, value = line[len(PREFIX) :].partition(b" ")
            if stage in stages and 0 < len(value) <= 16 and value.isdigit():
                yield line, stage, int(value)


def forward_timings(stderr: bytes, *, stages: set[bytes] = STAGES) -> None:
    """Forward stage records from a nested collector whose standard error is captured."""
    for line, _, _ in timing_lines(stderr, stages=stages):
        print(line.decode(), file=sys.stderr, flush=True)


def stage_durations_ms(stderr: bytes, *, stages: set[bytes] = STAGES) -> dict[str, int]:
    """Sum repeated intervals of the same stage before converting to milliseconds."""
    durations = Counter()
    for _, stage, duration in timing_lines(stderr, stages=stages):
        durations[stage.decode()] += duration
    return {stage: duration // NS_PER_MS for stage, duration in durations.items()}
