"""Version-bound local evidence. No object reads, inference, or writes during planning."""

import json
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException

from . import video_cache
from .analysis_manifest import Manifest, digest
from .auth import Actor
from .evidence_ocr import RECIPE as OCR
from .evidence_store import load_manifest

# UTF-8 bytes are a conservative ceiling for the offline fixture, not vendor token counts.
CHUNK_BYTES = 16_000
MAX_UNITS = 20_000
MAX_CHUNKS = 256


@dataclass(frozen=True)
class Material:
    manifest: Manifest
    header: dict
    units: list[dict]
    coverage: dict

    @property
    def fingerprint(self) -> str:
        """Bind evidence order, every occurrence and the underlying policy to this version."""
        return digest(
            [
                self.manifest.fingerprint,
                self.manifest.policy_revision,
                self.header,
                self.units,
                self.coverage,
            ]
        )


def _pieces(text: str):
    start = 0
    while start < len(text):
        end = min(len(text), start + 2000)
        if end < len(text):
            split = max(text.rfind(mark, start + 1000, end) for mark in "。；！？\n")
            if split > start:
                end = split + 1
            elif text[end - 1].isdigit() or text[end].isdigit():
                while end > start and text[end - 1] in "0123456789.,+-−":
                    end -= 1
                if end == start:
                    raise HTTPException(422, "unbounded_numeric_literal")
        yield start, text[start:end]
        start = end


def model_input(unit: dict) -> dict:
    """Only the stable selector and authorized text go to the synthetic upstream."""
    return {k: unit[k] for k in ("id", "kind", "text", "quality")}


def chunks(units: list[dict]) -> list[list[dict]]:
    """Pack ordered evidence without truncation. Overlap one short unit if it fits."""
    result = []
    batch = []
    used = 0
    for unit in units:
        item = model_input(unit)
        size = len(json.dumps(item, ensure_ascii=False).encode()) + 2
        if size > CHUNK_BYTES:
            raise HTTPException(422, "evidence_unit_too_large")
        if used + size > CHUNK_BYTES:
            result.append(batch)
            overlap = len(json.dumps(batch[-1], ensure_ascii=False).encode()) + 2
            batch = batch[-1:] if overlap <= 2000 and overlap + size <= CHUNK_BYTES else []
            used = overlap if batch else 0
        batch.append(item)
        used += size
    if batch:
        result.append(batch)
    if len(result) > MAX_CHUNKS:
        raise HTTPException(422, "article_limit")
    return result


def _lines(rows: list[dict]):
    grouped = {}
    for word in rows:
        line = tuple(word["structured"]["line"])
        grouped.setdefault(line, []).append(word)
    for words in grouped.values():
        box = [(min if i < 2 else max)(w["bbox"][i] for w in words) for i in range(4)]
        text = " ".join(w["text"] for w in words)
        quality = "candidate" if all(w["quality"] == "candidate" for w in words) else "uncertain"
        yield (
            text,
            quality,
            {"bbox": box, "first_word": words[0]["seq"], "last_word": words[-1]["seq"]},
        )


def assemble(manifest: Manifest, snapshot: dict, author: str | None, media: dict) -> Material:
    """Join text, image lines and timed evidence. Keep missing, excluded and uncertain slots."""
    header = {
        "title": snapshot.get("title"),
        "author": snapshot.get("author_name") or author,
        "author_origin": "snapshot"
        if snapshot.get("author_name")
        else "account"
        if author
        else "unknown",
        "published_at": snapshot.get("published_at"),
        "platform": manifest.metadata["platform"],
        "version": manifest.version,
        "layout": manifest.layout,
    }
    body = snapshot.get("body_text") or ""
    units = []
    gaps = []
    pictures = []
    videos = []
    text_count = 0
    visual_sources = set()
    scope = [manifest.source_id, manifest.content_id, manifest.version]

    def add(kind, text, quality, loc):
        for offset, part in _pieces(text):
            if not part.strip():
                continue
            if len(units) >= MAX_UNITS:
                raise HTTPException(422, "too_many_evidence_units")
            pos = {**loc, "offset": offset, "length": len(part)}
            units.append(
                {
                    "id": digest([scope, kind, pos, part]),
                    "kind": kind,
                    "text": part,
                    "quality": quality,
                    "location": pos,
                }
            )

    for b in manifest.blocks:
        kind = b["block_kind"]
        ordinal = b["ordinal"]
        loc = {"ordinal": ordinal, "role": b["role"]}
        if kind == "paragraph":
            span = b["metadata"]
            value = body[span["start"] : span["end"]]
            if value.strip():
                text_count += 1
                add(
                    "paragraph",
                    value,
                    "source",
                    {**loc, "paragraph_id": b["paragraph_id"], "start": span["start"]},
                )
            continue
        if kind not in ("image", "video"):
            continue
        record = {"ordinal": ordinal, "availability": b["availability"], "included": False}
        (pictures if kind == "image" else videos).append(record)
        if kind == "image":
            record["page_no"] = b["page_no"]
        if b["availability"] == "excluded":
            continue
        source = media.get((kind, str(b["object_id"]))) if b["availability"] == "ready" else None
        if not source:
            gaps.append(
                {
                    "ordinal": ordinal,
                    "reason": "not_prepared" if b["availability"] == "ready" else b["availability"],
                }
            )
            continue
        base = {
            **loc,
            "object_id": str(b["object_id"]),
            "analysis_id": str(source["id"]),
            "result_hash": source["result_sha256"],
        }
        before = len(units)
        if kind == "image" and source.get("manual"):
            result = source["result_meta"]
            record["material"] = result["material"]
            record["tiles"] = len(result["tiles"])
            if result["material"] == "non_content":
                record["availability"] = "excluded"
                continue
            if result["material"] == "unreadable":
                gaps.append({"ordinal": ordinal, "reason": "image_unreadable"})
                continue
            visual_sources.add("image")
            for row in source["rows"]:
                add(
                    "image",
                    row["text"],
                    row["quality"],
                    {
                        **base,
                        "page_no": b["page_no"],
                        "seq": row["seq"],
                        "bbox": row["bbox"],
                        "region": "tile",
                        "tile": row["structured"]["tile"],
                        "evidence_type": row["kind"],
                    },
                )
        elif kind == "image":
            for text, quality, anchor in _lines(source["rows"]):
                add(kind, text, quality, {**base, "page_no": b["page_no"], **anchor})
        else:
            stats = source["result_meta"]["coverage"]
            record["coverage"] = stats
            if source.get("manual") and stats.get("visual_windows"):
                visual_sources.add("video")
            if stats["state"] != "succeeded" or stats.get("frames", {}).get(
                "ocr_unavailable_frames"
            ):
                gaps.append({"ordinal": ordinal, "reason": "video_partial"})
            for row in source["rows"]:
                group = row["structured"]
                for pos, raw in enumerate(group["sources"]):
                    if source.get("manual") and pos:
                        continue
                    start, end = raw["start_ms"], raw["end_ms"]
                    if (
                        not 0 <= start <= end <= stats["duration_ms"]
                        or start == stats["duration_ms"]
                    ):
                        gaps.append({"ordinal": ordinal, "reason": "invalid_time"})
                        continue
                    anchor = {
                        **base,
                        "group": group["id"],
                        "seq": row["seq"],
                        "source_no": pos,
                        "start_ms": start,
                        "end_ms": end,
                        "track": raw.get("track"),
                        "bbox": raw.get("bbox"),
                    }
                    if source.get("manual"):
                        anchor.update(
                            origin=raw["origin"],
                            precision=raw.get("precision", "millisecond"),
                            sources=[
                                {
                                    "origin": s["origin"],
                                    "kind": s["kind"],
                                    "start_ms": s["start_ms"],
                                    "end_ms": s["end_ms"],
                                }
                                for s in group["sources"]
                            ],
                        )
                        if raw.get("precision") == "unknown":
                            anchor.update(start_ms=None, end_ms=None, sources=[])
                    add(
                        raw["kind"],
                        raw["text"],
                        "conflict"
                        if group["possible_conflicts"]
                        else group["quality"]
                        if source.get("manual")
                        else raw["quality"],
                        anchor,
                    )
        record["included"] = len(units) > before
        if not record["included"]:
            gaps.append({"ordinal": ordinal, "reason": "no_text_evidence"})
        elif any(u["quality"] in ("uncertain", "conflict") for u in units[before:]):
            gaps.append({"ordinal": ordinal, "reason": "unverified_values"})

    coverage = {
        "state": "insufficient_material" if not units else "partial" if gaps else "complete",
        "text": {"declared": manifest.metadata["paragraphs"], "included": text_count},
        "images": pictures,
        "videos": videos,
        "gaps": gaps,
        "visual_semantics": "+".join(sorted(visual_sources)) or "not_analyzed",
    }
    return Material(manifest, header, units, coverage)


def _bound(db, manifest: Manifest, kind: str, stage: str, recipe: str) -> dict:
    db.execute(
        """SELECT DISTINCT b.object_id,a.id,a.result_sha256,a.result_meta
         FROM data.analysis_manifests m JOIN data.analysis_blocks b ON b.manifest_id=m.id
         JOIN data.analysis_bindings x ON x.block_id=b.id
         JOIN data.media_analyses a ON a.id=x.analysis_id
         WHERE m.source_id=%s AND m.content_id=%s AND m.version=%s AND m.manifest_sha256=%s
           AND m.policy_revision=%s AND (m.expires_at IS NULL OR m.expires_at>now())
           AND b.block_kind=%s AND b.availability='ready' AND a.stage=%s AND a.recipe_sha256=%s""",
        (
            manifest.source_id,
            manifest.content_id,
            manifest.version,
            manifest.fingerprint,
            manifest.policy_revision,
            kind,
            stage,
            recipe,
        ),
    )
    found = db.fetchall()
    if not found:
        return {}
    by_id = {str(r["id"]): {**r, "rows": []} for r in found}
    db.execute(
        """SELECT analysis_id,seq,text,bbox,quality,structured FROM data.analysis_segments
               WHERE analysis_id=ANY(%s::uuid[]) ORDER BY analysis_id,seq LIMIT 100001""",
        (list(by_id),),
    )
    for i, row in enumerate(db.fetchall()):
        if i >= 100000:
            raise HTTPException(422, "too_many_segments")
        by_id[str(row["analysis_id"])]["rows"].append(row)
    return {(kind, str(r["object_id"])): by_id[str(r["id"])] for r in found}


def material(db, actor: Actor, content_id: UUID, version: int, *, write: bool = False) -> Material:
    """Revalidate the exact B and C manifests and their live bindings. No implicit media jobs."""
    images = load_manifest(db, actor, content_id, version, write=write)
    media = _bound(db, images, "image", "ocr", OCR)
    manifest = images
    if video_cache.enabled():
        manifest = load_manifest(db, actor, content_id, version, write=write, video=True)
        media.update(_bound(db, manifest, "video", "video_timeline", video_cache.video_recipe()))
    db.execute(
        """SELECT v.snapshot,c.author_name FROM data.content_versions v
         JOIN data.contents c ON c.id=v.content_id WHERE v.content_id=%s AND v.version=%s
         AND v.body_erased_at IS NULL AND c.status='active' AND data.body_visible(c.source_id,c.id,v.version)""",
        (str(content_id), version),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "version_unavailable")
    return assemble(manifest, row["snapshot"], row["author_name"], media)
