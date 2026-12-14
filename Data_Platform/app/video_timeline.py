"""C5: conservative alignment of time-coded local evidence, without a language model."""

import re
import unicodedata

from .analysis_manifest import digest

FUSION_REVISION = "ordered-near-2s-financial-literals-v1"
NEAR_MS = 2000
MAX_EVENTS = 50000
NUMBER = re.compile(r"[+\-−]?\d+(?:[.,]\d+)*")
UNIT = re.compile(
    r"人民币|美元|欧元|港元|亿|万|元|CNY|USD|EUR|HKD|RMB|[¥$€%]|预计|预测|已实现|实际", re.I
)


def _key(text: str) -> str:
    # Keep decimal separators, minus signs, parentheses, case, and units significant.
    cleaned = unicodedata.normalize("NFC", text).strip()
    # Two adjacent numeric columns must never become a single figure.
    cleaned = re.sub(r"(?<=\d)[\s。！？!?、，；;]+(?=\d)", "|", cleaned)
    return re.sub(r"[\s。！？!?、，；;]", "", cleaned)


def _metric(key: str) -> str | None:
    if not NUMBER.search(key):
        return None
    shape = NUMBER.sub("#", UNIT.sub("", key))
    return shape if re.search(r"[a-zA-Z\u4e00-\u9fff]", shape) else None


def align(events: list[dict], duration: int) -> list[dict]:
    """Merge near-identical reports, retain all provenance. Invalid time ranges fail closed."""
    if len(events) > MAX_EVENTS:
        raise ValueError("timeline_limit")
    groups = []
    latest = {}
    metrics = {}
    for item in sorted(events, key=lambda e: (e["start_ms"], e["end_ms"], e["kind"], e["ref"])):
        start, end = item["start_ms"], item["end_ms"]
        if not 0 <= start <= end <= duration or start == duration:
            raise ValueError("invalid_evidence_time")
        key = _key(item["text"])
        if not key:
            continue
        prior = latest.get(key)
        if prior and start <= prior["end_ms"] + NEAR_MS and len(prior["sources"]) < 64:
            prior["sources"].append(item)
            prior["end_ms"] = max(prior["end_ms"], end)
            if item["quality"] == "uncertain":
                prior["quality"] = "uncertain"
            continue
        group = {
            "id": digest([FUSION_REVISION, item["ref"], start, end, key]),
            "start_ms": start,
            "end_ms": end,
            "text": item["text"],
            "sources": [item],
            "quality": item["quality"],
            "possible_conflicts": [],
        }
        groups.append(group)
        latest[key] = group
        metric = _metric(key)
        if metric:
            other = metrics.get(metric)
            if other and start <= other["end_ms"] + NEAR_MS and _key(other["text"]) != key:
                other["possible_conflicts"].append(group["id"])
                group["possible_conflicts"].append(other["id"])
            metrics[metric] = group
    return groups
