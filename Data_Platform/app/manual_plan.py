"""Read-only manual estimates. Completing a plan always requires a separate signed-in submission."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from . import manual_budget as budget
from . import manual_evidence as evidence
from . import manual_image, manual_summary, manual_video
from .ai_media import ImageRef, VideoRef, require_manual, resolve
from .ai_providers import DEFAULT_MODEL, GLM_ALIAS
from .analysis_manifest import digest


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["generate", "refresh_summary", "retry_failed"] = "generate"
    pages: list[Annotated[int, Field(ge=1, le=10000, strict=True)]] | None = Field(
        default=None, max_length=40
    )
    clips: list[VideoRef] = Field(default_factory=list, max_length=2)
    allow_partial: StrictBool = True

    @model_validator(mode="after")
    def coherent(self):
        pages = self.pages or []
        if len(set(pages)) != len(pages):
            raise ValueError("duplicate_page")
        if self.action == "refresh_summary" and (pages or self.clips):
            raise ValueError("refresh_uses_existing_evidence")
        if len(self.clips) == 2:
            a, b = self.clips
            if a.sha256 == b.sha256 and max(a.start_ms, b.start_ms) < min(a.end_ms, b.end_ms):
                raise ValueError("overlapping_intervals")
        return self


class Submit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    expected_plan_hash: str = Field(pattern="^[a-f0-9]{64}$")
    max_cost_cny: str = Field(pattern=r"^(?:0|[1-9][0-9]{0,4})(?:\.[0-9]{1,6})?$")
    confirm_paid: StrictBool
    options: Options = Field(default_factory=Options)


@dataclass(frozen=True)
class Plan:
    data: dict
    images: list[ImageRef]
    cached: dict
    checkpoints: dict


def recipes() -> str:
    return digest(
        [
            manual_image.recipe(),
            manual_video.recipe(),
            manual_summary.recipe(),
            budget.policy(),
            budget.HOLDS,
        ]
    )


def base_hash(db, scope: evidence.Scope) -> str:
    """Include only live image results. This is sufficient to invalidate old pre-send estimates."""
    return digest(
        [
            scope.stamp,
            manual_image.recipe(),
            manual_video.recipe(),
            manual_summary.recipe(),
            {sha: hit["result_sha256"] for sha, hit in evidence.hits(db, scope).items()},
        ]
    )


def estimate(db, scope: evidence.Scope, options: Options) -> Plan:
    """Plan selected new pages, existing evidence and optional visual supplements with no external IO."""
    m = scope.manifest
    found = evidence.hits(db, scope)
    ready = {
        b["page_no"]
        for b in m.blocks
        if b["block_kind"] == "image" and b["availability"] == "ready"
    }
    if options.pages and (not scope.allow_images or not set(options.pages) <= ready):
        raise HTTPException(403, "page_unavailable")
    if options.clips and not scope.allow_native:
        raise HTTPException(403, "video_export_denied")
    for clip in options.clips:
        if m.videos.get(clip.sha256) != str(clip.object_id):
            raise HTTPException(409, "clip_changed")
    images = []
    if scope.allow_images and options.action != "refresh_summary":
        images = [r for r in manual_image.ordered_images(m, options.pages) if r.sha256 not in found]
    source = evidence.collect(db, scope)
    try:
        packed = manual_summary.pack(source)
    except ValueError:
        raise HTTPException(422, "summary_input_limit") from None
    if not packed.calls and not images and not options.clips:
        raise HTTPException(422, "insufficient_material")
    if not options.allow_partial and (
        options.clips
        or source.coverage["videos"]
        or any(
            gap["reason"] != "not_prepared"
            or not any(
                b["ordinal"] == gap["ordinal"] and b["media_sha256"] in {i.sha256 for i in images}
                for b in m.blocks
            )
            for gap in source.coverage["gaps"]
        )
    ):
        raise HTTPException(409, "partial_not_allowed")
    count = max(1, packed.calls)
    base = base_hash(db, scope)
    checkpoints = {}
    cached_revision = None
    if not images and not options.clips:
        if options.action == "generate":
            db.execute(
                """SELECT t.id,t.checkpoint->>'result_base' AS result_base,t.state
                FROM data.analysis_tasks t JOIN data.analysis_manifests m ON m.id=t.manifest_id
                WHERE (m.source_id,m.content_id,m.version)=(%s,%s,%s)
                AND t.state IN ('succeeded','partial') AND t.checkpoint->>'kind'='manual_v1'
                ORDER BY t.created_at DESC,t.id DESC LIMIT 1""",
                (m.source_id, m.content_id, m.version),
            )
            prior = db.fetchone()
            if (
                prior
                and prior["result_base"] == base
                and (options.allow_partial or prior["state"] == "succeeded")
            ):
                cached_revision = str(prior["id"])
        if options.action == "retry_failed" and packed.calls > 1:
            db.execute(
                """SELECT t.checkpoint->'extracts' AS extracts FROM data.analysis_tasks t
                 JOIN data.analysis_manifests m ON m.id=t.manifest_id
                 WHERE (m.source_id,m.content_id,m.version)=(%s,%s,%s)
                 AND t.checkpoint->>'kind'='manual_v1' AND t.checkpoint->>'stamp'=%s
                 ORDER BY t.created_at DESC,t.id DESC LIMIT 1""",
                (m.source_id, m.content_id, m.version, scope.stamp),
            )
            prior = db.fetchone()
            valid = {manual_summary.batch_key(packed, b) for b in packed.batches}
            if prior and prior["extracts"]:
                checkpoints = {k: v for k, v in prior["extracts"].items() if k in valid}
                count -= len(checkpoints)
    # An unforeseen expansion is stopped before any additional unapproved call.
    actions = (
        ["image"] * len(images)
        + ["video"] * len(options.clips)
        + ["extract"] * (count - 1)
        + ["summary"]
    )
    if cached_revision:
        actions = []
    total = sum((Decimal(budget.HOLDS[stage]) for stage in actions), Decimal(0))
    plan_hash = digest(
        [base, options.model_dump(mode="json"), actions, recipes(), checkpoints, cached_revision]
    )
    blocked = None
    try:
        require_manual(bool(options.clips))
        resolve(DEFAULT_MODEL, "text", manual_summary.LIMIT)
        if images:
            resolve(DEFAULT_MODEL, "image", manual_image.LIMIT)
        if options.clips:
            resolve(GLM_ALIAS, "video", manual_video.LIMIT)
        if len(actions) > budget.policy()["calls"]:
            raise HTTPException(402, "manual_call_limit")
        budget.check(db, m, total)
    except HTTPException as error:
        blocked = error.detail
    return Plan(
        {
            "plan_hash": plan_hash,
            "action": options.action,
            "estimated_calls": len(actions),
            "cost_ceiling_cny": str(total),
            "tariff": budget.PRICE_VERSION,
            "actions": actions,
            "models": [DEFAULT_MODEL] + ([GLM_ALIAS] if options.clips else []),
            "new_images": len(images),
            "cached_images": len(found),
            "reused_videos": len(scope.prior),
            "clips": len(options.clips),
            "blocked": None if cached_revision else blocked,
            "cached_revision": cached_revision,
            "reused_batches": len(checkpoints),
            "coverage_before": source.coverage,
        },
        images,
        found,
        checkpoints,
    )
