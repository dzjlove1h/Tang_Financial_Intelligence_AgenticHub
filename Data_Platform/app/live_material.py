"""Read only the requested source/version, and prepare bounded in-memory model inputs."""

import json
import os
import subprocess
from dataclasses import dataclass, field, replace
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from PIL import Image

from . import ai_media, live_video, manual_evidence, manual_video
from .analysis_manifest import digest
from .auth import Actor
from .db import database
from .evidence_store import load_manifest
from .fusion_inputs import Material
from .summary_images import MAX_TOTAL_BYTES

MEDIA_UNAVAILABLE = (
    OSError,
    ValueError,
    RuntimeError,
    BotoCoreError,
    ClientError,
    subprocess.SubprocessError,
    Image.DecompressionBombError,
)
MAX_PICTURES = 20
MAX_TEXT_BYTES = 128_000
PLATFORMS = {"wechat": "微信公众号", "x": "X", "xiaohongshu": "小红书", "douyin": "抖音"}
KINDS = {
    "image": "配图识别",
    "speech": "语音",
    "transcript": "转写",
    "screen_text": "画面文字",
    "scene": "画面",
    "subtitle": "字幕",
    "burned_caption_candidate": "字幕",
}


@dataclass(frozen=True)
class Snapshot:
    scope: manual_evidence.Scope = field(repr=False)
    material: Material = field(repr=False)
    pictures: tuple[tuple[str, ai_media.Asset], ...] = field(repr=False)
    video: tuple[ai_media.VideoSource, ai_media.Asset] | None = field(repr=False)
    speech: bool

    @property
    def requires_consent(self) -> bool:
        """True for a proposal only. The reader must verify a single-use approval before I/O."""
        return self.video is not None or "x_once" in self.scope.manifest.metadata

    @property
    def stamp(self) -> str:
        """Bind a page receipt to the active source, evidence, policies and archived media."""
        original = None
        if self.video:
            ref, asset = self.video
            original = [live_video.MODE, str(ref.object_id), ref.sha256, asset.mime]
        return digest([self.scope.stamp, self.material.fingerprint, original])


def snapshot(actor: Actor, content_id: UUID, version: int) -> Snapshot:
    """Read a single authorized article. No publication lookup, implicit insert or media job."""
    with database() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        m = load_manifest(db, actor, content_id, version, video=True, realtime=True)
        if proposal := m.metadata.get("x_once"):
            # This plan is signed and requires explicit confirmation at the stream endpoint.
            scope = manual_evidence.Scope(
                m,
                allow_images=True,
                allow_transcript=proposal["reuse"],
                allow_native=proposal["visual"],
                prior=manual_video.existing(db, m) if proposal["reuse"] else {},
            )
        else:
            scope = manual_evidence.authorized_scope(db, m)
        material = manual_evidence.collect(db, scope)
        served = {
            p["ordinal"]
            for p in material.coverage["images"]
            if p["included"] or p["availability"] == "excluded"
        }
        pictures = {}
        video = None
        for b in m.blocks:
            if b["availability"] != "ready" or b["block_kind"] not in ("image", "video"):
                continue
            sha = b["media_sha256"]
            if b["block_kind"] == "image":
                if (
                    not scope.allow_images
                    or sha in pictures
                    or b["ordinal"] in served
                    or len(pictures) >= MAX_PICTURES
                ):
                    continue
                ref = ai_media.ImageRef(type="image", object_id=m.images[sha], sha256=sha)
                pictures[sha] = ai_media.get_asset(db, m, ref)
            elif (
                video is None
                and scope.allow_native
                and sha not in scope.prior
                and os.getenv("DP_LIVE_VIDEO") == "true"
            ):
                ref = ai_media.VideoSource(type="video", object_id=m.videos[sha], sha256=sha)
                video = (ref, ai_media.get_asset(db, m, ref))
        db.execute(
            """SELECT coalesce((SELECT enabled FROM data.speech_model_settings WHERE org_id=%s),true)
                      AND NOT EXISTS(SELECT 1 FROM data.retention_policies
                          WHERE source_id=%s AND kind='audio' AND NOT storage_allowed) AS enabled""",
            (actor.org_id, m.source_id),
        )
        return Snapshot(
            scope, material, tuple(pictures.items()), video, bool(db.fetchone()["enabled"])
        )


def visual_input(article: Snapshot, dispatch) -> tuple[Material, bool]:
    """Merge one confirmed original in memory. Never persist or override existing evidence."""
    if article.video is None or not article.scope.allow_native:
        raise HTTPException(403, "video_export_denied")
    ref, asset = article.video
    if article.scope.manifest.videos.get(ref.sha256) != str(ref.object_id):
        raise HTTPException(409, "material_changed")
    timeline, has_audio = live_video.analyze(ref, asset, dispatch)
    scope = replace(article.scope, prior={**article.scope.prior, ref.sha256: timeline})
    with database() as db:
        db.execute("SET TRANSACTION READ ONLY")
        return manual_evidence.collect(db, scope), has_audio


def _label(unit: dict) -> str:
    pos = unit["location"]
    if unit["kind"] == "paragraph":
        return "段" + str(pos["paragraph_id"]).removeprefix("p")
    if unit["kind"] == "image":
        return "图" + str(pos["page_no"]) + "识别"
    ms = pos.get("start_ms")
    ts = f"{ms // 60000:02d}:{ms // 1000 % 60:02d}" if ms is not None else "时间未知"
    return "视频" + ts + " " + KINDS.get(unit["kind"], "材料")


def _safe(data) -> str:
    return (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def prepare(
    article: Snapshot,
    material: Material,
    *,
    has_audio: bool | None = None,
    invalid_video_reply: bool = False,
) -> tuple[str | list[dict], dict]:
    """Use exact original pictures once per hash and expose skipped material as a coverage gap."""
    images = {}
    size = 0
    for sha, asset in article.pictures:
        if size >= MAX_TOTAL_BYTES:
            break
        try:
            raw = ai_media.read_image(asset)
            if size + len(raw) > MAX_TOTAL_BYTES:
                continue
            images[sha] = ai_media.part(raw, "image")
            size += len(raw)
        except MEDIA_UNAVAILABLE:
            continue
    lines = []
    used = set()
    included = set()
    original_kinds = set()
    nbytes = 0
    clipped = False
    uncertain = False
    for unit in material.units:
        if unit["quality"] in ("uncertain", "conflict"):
            uncertain = True
            continue
        pos = unit["location"]
        key = (unit["kind"], unit["text"].strip())
        if key in used:
            continue
        line = [pos["ordinal"], _label(unit), unit["text"]]
        nbytes += len(_safe(line).encode()) + 1
        if nbytes > MAX_TEXT_BYTES:
            clipped = True
            break
        lines.append(line)
        used.add(key)
        included.add(pos["ordinal"])
        if pos.get("origin") == live_video.MODE:
            original_kinds.update(s["kind"] for s in pos["sources"])
    pictures = [p for p in material.coverage["images"] if p["availability"] != "excluded"]
    videos = [v for v in material.coverage["videos"] if v["availability"] != "excluded"]
    direct = {}
    for b in material.manifest.blocks:
        sha = b.get("media_sha256")
        if b["block_kind"] == "image" and b["availability"] == "ready" and sha in images:
            direct.setdefault(sha, []).append([b["ordinal"], b["page_no"]])
            included.add(b["ordinal"])
    if not lines and not direct:
        raise HTTPException(422, "insufficient_material")
    nimages = sum(p["ordinal"] in included for p in pictures)
    nvideos = sum(v["ordinal"] in included for v in videos)
    gaps = []
    if clipped:
        gaps.append("长文超过单次上限，后段未纳入")
    if uncertain:
        gaps.append("疑读或冲突数据未采用")
    if nimages < len(pictures):
        gaps.append(f"有 {len(pictures) - nimages} 张图片未纳入")
    if nvideos < len(videos):
        gaps.append(f"有 {len(videos) - nvideos} 段视频没有可用证据")
    original = None
    if article.video and has_audio is not None:
        original = {
            "mode": live_video.MODE,
            "audio_track": has_audio,
            "speech": "speech" in original_kinds,
            "captions": "burned_caption_candidate" in original_kinds,
            "visual": bool(original_kinds & {"scene", "screen_text"}),
        }
        if not original["speech"]:
            gaps.append("视频语音未覆盖" if has_audio else "原视频无音轨")
        if not original["captions"]:
            gaps.append("未取得可用字幕")
        if not original["visual"]:
            gaps.append("未取得可用画面信息")
        if original_kinds:
            gaps.append("全片仅提取关键内容")
    elif article.video:
        gaps.append("视频结果格式无效" if invalid_video_reply else "原视频未能解析")
    if any(
        v["ordinal"] in included and v.get("coverage", {}).get("origin") != live_video.MODE
        for v in videos
    ):
        gaps.append("视频仅覆盖已有转写或局部画面")
    header = material.header
    summary = {
        "type": "material",
        "realtime": True,
        "version": material.manifest.version,
        "coverage": "；".join(gaps) or "完整",
        "paragraphs": sum(
            1
            for b in material.manifest.blocks
            if b["block_kind"] == "paragraph" and b["ordinal"] in included
        ),
        "images": nimages,
        "image_total": len(pictures),
        "inline_images": len(direct),
        "videos": nvideos,
        "video_total": len(videos),
        "reused_videos": len(article.scope.prior),
        "video_input": original,
    }
    data = {
        "来源": PLATFORMS.get(header["platform"], "未知"),
        "作者": (header["author"] or "")[:250],
        "标题": (header["title"] or "")[:1500],
        "发布时间": header["published_at"],
        "版本": header["version"],
        "材料覆盖": summary["coverage"],
        "顺序、出处与材料": lines,
    }
    text = "请根据以下内容生成财经摘要。图片序号沿用原文。\n<article>\n" + _safe(data)
    if not direct:
        return text + "\n</article>", summary
    parts = [{"type": "text", "text": text}]
    for sha, positions in direct.items():
        parts.extend(
            [{"type": "text", "text": "原图位置（顺序、图号）" + _safe(positions)}, images[sha]]
        )
    parts.append({"type": "text", "text": "</article>"})
    return parts, summary
