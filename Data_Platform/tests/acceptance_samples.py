"""Consume the pre-authorized sample stream only in a disposable, internal media container."""

import hashlib
import io
import json
import os
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from app import evidence_ocr
from app.analysis_manifest import build_manifest, digest
from app.fusion_engine import FusionError, fuse, simulate
from app.fusion_inputs import assemble, chunks
from app.video_frames import frame_coverage, scan_window, windows
from app.video_probe import probe
from app.video_text import frame_png, inspect_png
from app.video_timeline import align


def _image(raw, sha):
    with patch("app.evidence_ocr.object_store.client") as stub:
        stub.return_value.get_object.return_value = {"Body": io.BytesIO(raw)}
        meta, words = evidence_ocr.local_ocr("fixture", sha)
    return {"rows": [dict(w, seq=i) for i, w in enumerate(words, 1)], "result_meta": meta}


def _video(path, asset, segments, report):
    started = perf_counter()
    mime = asset["media_type"]
    info = probe(path, mime)
    duration = info["duration_ms"]
    events = []
    report["rounded_ends"] = 0
    for i, part in enumerate(segments):
        # Only the adapter for old millisecond-rounded intervals may trim the final 1 ms.
        if part["end_ms"] == duration + 1 and 0 <= part["start_ms"] < duration:
            part = dict(part, end_ms=duration)
            report["rounded_ends"] += 1
        events.append(
            {
                **part,
                "kind": "speech" if part["kind"] == "speech" else "screen_text",
                "quality": "candidate",
                "ref": digest(["legacy", i]),
            }
        )
    report["legacy"] = dict(Counter(u["kind"] for u in segments))
    report["legacy_frame_end"] = max(
        (s["end_ms"] for s in segments if s["kind"] == "frame"), default=None
    )
    report["speech_end"] = max(
        (s["end_ms"] for s in segments if s["kind"] == "speech"), default=None
    )
    report["duration"] = duration
    scans = [scan_window(path, mime, info, a, b) for a, b in windows(duration)]
    report["scan_s"] = round(perf_counter() - started, 2)
    coverage = frame_coverage(duration, scans)
    report["frames"] = coverage
    # Check a bounded representative per window, including the final sampled PTS.
    at = perf_counter()
    checked = 0
    for scan in scans if evidence_ocr.recognize_png is not None else []:
        if not scan["frames"]:
            continue
        pts = scan["frames"][-1]["at_ms"]
        image = inspect_png(frame_png(path, mime, info["video"], pts))
        checked += 1
        for n, line in enumerate(image["lines"]):
            events.append(dict(line, start_ms=pts, end_ms=pts, ref=digest([pts, n])))
    report["ocr_frames"] = checked
    report["local_ocr_available"] = evidence_ocr.recognize_png is not None
    report["ocr_s"] = round(perf_counter() - at, 2)
    valid = [
        e
        for e in events
        if 0 <= e["start_ms"] < duration and e["start_ms"] <= e["end_ms"] <= duration
    ]
    report["invalid_time"] = len(events) - len(valid)
    groups = align(valid, duration)
    return {
        "rows": [{"seq": i, "structured": g} for i, g in enumerate(groups, 1)],
        "result_meta": {
            "coverage": {"state": "partial", "duration_ms": duration, "frames": coverage}
        },
    }


def _receive(asset, tmp):
    size = int(sys.stdin.buffer.readline())
    if not 0 < size <= 512 * 1024**2:
        raise ValueError("invalid length")
    sha = hashlib.sha256()
    path = Path(tmp) / "sample"
    with path.open("wb") as out:
        while size:
            chunk = sys.stdin.buffer.read(min(1024**2, size))
            if not chunk:
                raise EOFError
            sha.update(chunk)
            out.write(chunk)
            size -= len(chunk)
    if sha.hexdigest() != asset["sha256"]:
        raise ValueError("hash mismatch")
    return path


def _review(data):
    report = data["report"]
    if data.get("blocked"):
        return dict(report, status="denied", media_reads=0)
    row = data["row"]
    assets = data["assets"]
    manifest = build_manifest(row, assets)
    report["layout"] = manifest.layout
    report["pages"] = manifest.metadata["pages"]
    media = {}
    errors = []
    cache = {}
    for asset in assets:
        with TemporaryDirectory() as tmp:
            path = _receive(asset, tmp)
            sha = asset["sha256"]
            if sha not in cache:
                try:
                    if asset["kind"] == "image":
                        parsed = _image(path.read_bytes(), sha)
                    else:
                        parsed = _video(path, asset, data["segments"], report)
                except Exception as e:
                    code = str(e)
                    if code not in {"unsupported_image", "image_too_large", "local_ocr_removed"}:
                        raise
                    errors.append(code)
                    continue
                cache[sha] = dict(parsed, id=asset["id"], result_sha256=digest(parsed))
            media[asset["kind"], asset["id"]] = cache[sha]
    report.update(verified_objects=len(assets), errors=errors)
    source = assemble(manifest, row["snapshot"], row.get("author_name"), media)
    report["kinds"] = dict(Counter(u["kind"] for u in source.units))
    report["chunks"] = len(chunks(source.units))
    images = source.coverage["images"]
    report["included"] = sum(i["included"] for i in images)
    report["gaps"] = dict(Counter(g["reason"] for g in source.coverage["gaps"]))
    report["positional_matches"] = sum(
        b["availability"] == "ready" and b.get("object_id") in {a["id"] for a in assets}
        for b in manifest.blocks
        if b["block_kind"] == "image"
    )
    if report["id"] == "981a3072":
        refs = [s["ref"] for s in row["snapshot"]["reading_layout"]["blocks"] if s.get("ref")]
        report["inline_order"] = [
            b["declared_ref"]
            for b in manifest.blocks
            if b["block_kind"] == "image" and b["availability"] == "ready"
        ] == refs
    if report["platform"] == "xiaohongshu":
        from app.content_archive import content_asset_id

        ordered = [b["object_id"] for b in manifest.blocks if b["block_kind"] == "image"]
        report["original_order"] = ordered == [
            str(content_asset_id("xiaohongshu", row["id"], row["version"], "image", n))
            for n in range(20)
        ]
        report["ninth"] = dict(
            Counter(u["quality"] for u in source.units if u["location"].get("page_no") == 9)
        )
    if report["id"] == "7b8a193b":
        page = "".join("".join(u["text"].split()) for u in source.units if u["kind"] == "image")
        report["table"] = {
            k: page.count(k) for k in ("30日", "60日", "90日", "万泰生物", "待更新", "308", "BRED")
        }
    try:
        output = fuse(source, simulate)
    except FusionError as e:
        return dict(report, status=str(e))
    origins = {u["id"]: u for u in source.units}
    if report["platform"] == "xiaohongshu":
        ninth = [
            c
            for c in output["claims"]
            if any(origins[i]["location"].get("page_no") == 9 for i in c["evidence_ids"])
        ]
        report["page9_numbers"] = sum(bool(c["metric_refs"]) for c in ninth)
        report["page9_unclear"] = sum(
            bool(c["metric_refs"]) and bool(c["uncertainty"]) for c in ninth
        )
        report["page9_wrong"] = sum(
            "218" in "".join(c["text"].split()) and not c["uncertainty"] for c in ninth
        )
    if report["id"] == "7b8a193b":
        report["bad_entity_unflagged"] = sum(
            "BRED" in "".join(c["text"].split()) and not c["uncertainty"] for c in output["claims"]
        )
        report["missing_flagged"] = sum(
            "待更新" in "".join(c["text"].split()) and bool(c["uncertainty"])
            for c in output["claims"]
        )
    ids = [e for c in output["claims"] for e in c["evidence_ids"]]
    report.update(
        status=output["coverage_detail"]["state"],
        claims=len(output["claims"]),
        refs=len(ids),
        orphan=sum(i not in origins for i in ids),
        nonliteral=sum(
            not any(c["text"] in origins[i]["text"] for i in c["evidence_ids"])
            for c in output["claims"]
        ),
        dropped=output["coverage_detail"]["dropped_claims"],
        unsafe_218="218" in output["summary"] if report["platform"] == "xiaohongshu" else False,
        uncertain=sum(bool(c["uncertainty"]) for c in output["claims"]),
    )
    return report


if __name__ == "__main__":
    if (
        os.getenv("DP_REVIEW_PIPE") != "026-local-only"
        or os.getenv("DP_FUSION_TEST_ISOLATED") != "1"
    ):
        raise SystemExit("only the disposable review project is supported")
    for _ in range(8):
        result = _review(json.loads(sys.stdin.buffer.readline()))
        print("REVIEW", json.dumps(result, ensure_ascii=False), flush=True)
        if result["platform"] == "x":
            if result["status"] != "denied" or result["media_reads"] != 0:
                raise RuntimeError("X rights check failed")
            continue
        if (
            result["status"] not in ("partial", "complete")
            or not result["refs"]
            or any(
                result.get(k)
                for k in (
                    "orphan",
                    "nonliteral",
                    "invalid_time",
                    "unsafe_218",
                    "page9_wrong",
                    "bad_entity_unflagged",
                )
            )
            or not result.get("inline_order", True)
            or not result.get("original_order", True)
            or result.get("legacy", {}).get("speech") != result["kinds"].get("speech")
        ):
            raise RuntimeError("Sample review failed")
