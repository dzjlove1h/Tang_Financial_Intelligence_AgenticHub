"""Version-local positions and source-scoped cache keys. Never store signed media URLs."""

import hashlib
import json
import re
from dataclasses import dataclass

from .content_archive import content_asset_id

EXCLUDED = {
    "cover",
    "poster",
    "avatar",
    "qr",
    "qrcode",
    "ad",
    "advertisement",
    "decoration",
    "live_notice",
}


def digest(value: object) -> str:
    """Hash stable structured input, preserving list order and repeated appearances."""
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass
class Manifest:
    source_id: str
    content_id: str
    version: int
    layout: str
    blocks: list[dict]
    metadata: dict
    policy_revision: str
    expires_at: object

    @property
    def fingerprint(self) -> str:
        return digest(
            [
                1,
                self.source_id,
                self.content_id,
                self.version,
                self.layout,
                self.metadata,
                self.blocks,
            ]
        )

    def plan(self, recipe: str) -> str:
        return digest([self.fingerprint, self.policy_revision, recipe, "local_only"])

    @property
    def videos(self) -> dict[str, str]:
        """Deduplicate only explicitly enabled, locally archived videos."""
        return {
            b["media_sha256"]: b["object_id"]
            for b in self.blocks
            if b["block_kind"] == "video" and b["availability"] == "ready"
        }

    @property
    def images(self) -> dict[str, str]:
        """Return one representative object per ready, in-scope file."""
        return {
            b["media_sha256"]: b["object_id"]
            for b in self.blocks
            if b["block_kind"] == "image" and b["availability"] == "ready"
        }


def _declared(row: dict, assets: dict[str, dict]) -> list[tuple[str, str, str | None]]:
    """Return ordered (role, ref, object id) declarations including missing slots."""
    snapshot = row["snapshot"]
    platform = row["platform"]
    if platform == "xiaohongshu":
        media = snapshot.get("xiaohongshu_media") or {}
        return [
            (
                role,
                f"{role}-{slot}",
                content_asset_id(platform, str(row["id"]), row["version"], role, slot),
            )
            for role in ("image", "video")
            for slot in range(len(media.get(role + "s") or []))
        ]
    refs = {a["ref"]: i for i, a in assets.items() if a["ref"]}
    urls = {(a["role"], a["source_url"]): i for i, a in assets.items() if a.get("source_url")}
    items = []
    for i, m in enumerate(snapshot.get(f"{platform}_media") or []):
        if not isinstance(m, dict):
            continue
        role = m.get("role", "image")
        ref = m.get("ref")
        if platform == "wechat" and not ref:
            # Same canonical reference as scripts/wechat_layout.asset_reference.
            raw = json.dumps([role, m.get("url"), m.get("marker")], ensure_ascii=False)
            ref = hashlib.sha256(raw.encode()).hexdigest()
        items.append((role, ref or f"slot-{i}", refs.get(ref) or urls.get((role, m.get("url")))))
    return items


def build_manifest(row: dict, objects: list[dict]) -> Manifest:
    """Map an authorized version to stable blocks. Missing declarations retain their position."""
    snap = row["snapshot"]
    assets = {str(a["id"]): a for a in objects}
    declared = _declared(row, assets)
    by_ref = {ref: (role, oid) for role, ref, oid in declared}
    by_ref.update({o["ref"]: (o["role"], i) for i, o in assets.items() if o["ref"]})
    used, placed = set(), set()
    blocks = []
    page = 0

    def add(kind, role, **fields):
        block = dict(
            ordinal=len(blocks) + 1,
            block_kind=kind,
            role=role,
            paragraph_id=None,
            object_id=None,
            declared_ref=None,
            page_no=None,
            text_sha256=None,
            media_sha256=None,
            availability="ready",
            metadata={},
        )
        block.update(fields)
        blocks.append(block)

    def place(role, ref, oid):
        nonlocal page
        a = assets.get(oid)
        used.add(oid)
        placed.add(ref)
        role = a["role"] if a else role
        kind = (
            a["kind"] if a else ("video" if role in {"video", "player", "live_notice"} else "image")
        )
        state = "missing"
        if role in EXCLUDED:
            state = "excluded"
        elif kind == "video" and row.get("video_mode"):
            if not row.get("video_allowed"):
                state = "blocked"
            elif role == "player" or (a and a["status"] == "reference"):
                state = "reference_only"
            elif a:
                state = (
                    "ready"
                    if a["usable"] and re.fullmatch(r"[0-9a-f]{64}", a.get("sha256") or "")
                    else "unavailable"
                )
        elif kind == "video":
            state = (
                "deferred" if a and a["status"] == "ready" else "reference_only" if a else "missing"
            )
        elif not row["image_allowed"]:
            state = "blocked"
        elif a:
            state = (
                "ready"
                if a["usable"] and re.fullmatch(r"[0-9a-f]{64}", a.get("sha256") or "")
                else "unavailable"
            )
        is_page = kind == "image" and state != "excluded"
        page += int(is_page)
        add(
            kind,
            role,
            object_id=oid if a else None,
            declared_ref=ref,
            page_no=page if is_page else None,
            media_sha256=a["sha256"] if state == "ready" else None,
            availability=state,
        )

    body = snap.get("body_text") or ""
    lines = body.split("\n") if body else []
    layout = snap.get("reading_layout") or {}
    slots = layout.get("blocks") or []
    original = layout.get("schema") == 1 and [s["line"] for s in slots if "line" in s] == list(
        range(1, len(lines) + 1)
    )
    # Gallery positions come from the original page array, never object arrival order.
    if row["platform"] == "xiaohongshu" and declared:
        original = False
    offset = 0
    for slot in slots if original else ({"line": n + 1} for n in range(len(lines))):
        if "line" in slot:
            n = slot["line"]
            line = lines[n - 1]
            add(
                "paragraph",
                slot.get("style", "text") or "text",
                paragraph_id=f"p{n}",
                text_sha256=hashlib.sha256(line.encode()).hexdigest(),
                metadata={"line": n, "start": offset, "end": offset + len(line)},
            )
            offset += len(line) + 1
        elif slot.get("ref"):
            ref = slot["ref"]
            role, oid = by_ref.get(ref, (slot.get("role", "image"), None))
            place(role, ref, oid)
        elif slot.get("style") == "divider":
            add("divider", "divider")
    for role, ref, oid in declared:
        if original and (ref in placed or oid is not None and oid in used):
            continue
        place(role, ref, oid)
    for oid, a in assets.items():
        if oid not in used:
            place(a["role"], a["ref"], oid)
    mode = (
        "original"
        if original
        else "gallery"
        if row["platform"] == "xiaohongshu" and declared
        else ("grouped" if declared or assets else "text" if lines else "empty")
    )
    meta = {
        "platform": row["platform"],
        "content_hash": row["content_hash"],
        "author_source": "snapshot" if snap.get("author_name") else "content",
        "header_sha256": digest(
            [
                snap.get("title"),
                snap.get("author_name") or row["author_name"],
                snap.get("published_at"),
                snap.get("published_precision"),
                snap.get("source_url"),
            ]
        ),
        "pages": page,
        "paragraphs": len(lines),
    }
    if row.get("video_mode"):
        meta["video_mode"] = True
    return Manifest(
        str(row["source_id"]),
        str(row["id"]),
        row["version"],
        mode,
        blocks,
        meta,
        row["policy_revision"],
        row["expires_at"],
    )


def coverage(manifest: Manifest, hits: dict, errors: dict[str, str]) -> dict:
    """Count page occurrences separately from unique files. OCR never certifies chart values."""
    missing, failed, uncertain, ready, pending = [], [], [], [], []
    for block in manifest.blocks:
        page = block["page_no"]
        if page is None:
            continue
        sha = block["media_sha256"]
        if block["availability"] != "ready":
            missing.append({"page": page, "reason": block["availability"]})
        elif sha in errors:
            failed.append({"page": page, "reason": errors[sha]})
        elif sha in hits:
            ready.append(page)
            meta = hits[sha]["result_meta"]
            if meta["uncertain"] or meta["no_text"]:
                uncertain.append(page)
        else:
            pending.append(page)
    videos = sum(
        b["block_kind"] == "video" and b["availability"] != "excluded" for b in manifest.blocks
    )
    return {
        "coverage": "partial"
        if missing or failed or pending or uncertain or videos
        else "succeeded",
        "ocr_pages": ready,
        "unverified_pages": uncertain,
        "missing": missing,
        "failed": failed,
        "pending": pending,
        "excluded": sum(b["availability"] == "excluded" for b in manifest.blocks),
        "deferred_videos": videos,
        "local_only": True,
        "verified_financial_data": False,
    }
