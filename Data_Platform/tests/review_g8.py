"""G8 single-version *offline* acceptance. Never enqueue a job or contact any provider.

Use in the API container with libpq read-only and one explicit pre-approved scope. Only
aggregate counters are emitted. The exact IDs, article text and asset URLs stay local.
"""

import json
import os
import sys
from collections import Counter
from uuid import UUID

from fastapi import HTTPException

from app import ai_media, manual_evidence, manual_image, manual_jobs, manual_plan, manual_summary
from app.ai_media import Answer
from app.auth import Actor
from app.content_archive import content_asset_id
from app.db import database
from app.enrichment import result

# One CLI argument, v1 only. No iterator over the library and no wildcard source.
SAMPLES = {
    "faf33966": ("wechat", 10387, 0),
    "981a3072": ("wechat", 4693, 15),
    "7b8a193b": ("wechat", 4683, 11),
    "3ac75d9a": ("xiaohongshu", 0, 20),
    "ba0699a5": ("x", 413, 4),
    "d844a85f": ("douyin", 519, None),
}
TARGETS = {"7b8a193b": (4, "3623e507", 125495), "3ac75d9a": (9, "97590d36", 194161)}


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


def identify(db, sample):
    """Fail closed unless the configured operator owns this selected, active sample."""
    require(sample in SAMPLES, "unknown_sample")
    db.execute("SHOW transaction_read_only")
    require(db.fetchone()["transaction_read_only"] == "on", "read_only_required")
    db.execute(
        """SELECT c.id,c.source_id,s.org_id,m.user_id,m.role,c.platform,
             length(v.snapshot->>'body_text') AS chars,
             v.snapshot->'reading_layout'->'blocks' AS layout
          FROM data.contents c JOIN data.sources s ON c.source_id=s.id
          JOIN data.content_versions v ON v.content_id=c.id
          JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=coalesce(s.owner_id,s.created_by)
          WHERE c.id BETWEEN %s::uuid AND %s::uuid AND v.version=1 AND m.status='active'
            AND s.business_status='active' AND c.status='active' AND v.body_erased_at IS NULL
            AND (s.scope='personal' OR m.role='admin') AND data.body_visible(s.id,c.id,1)
            AND (m.org_id::text || '/' || m.user_id::text)=%s LIMIT 2""",
        (sample + "0" * 24, sample + "f" * 24, os.environ.get("DP_G8_OPERATOR", "")),
    )
    rows = db.fetchall()
    require(len(rows) == 1, "snapshot_unavailable")
    row = rows[0]
    require((row["platform"], row["chars"]) == SAMPLES[sample][:2], "snapshot_changed")
    return row, Actor(row["org_id"], row["user_id"], row["role"]), UUID(str(row["id"]))


def counts(db, cid):
    db.execute(
        """SELECT
          (SELECT count(*) FROM data.content_processing_runs WHERE content_id=%(id)s AND input_content_version=1) runs,
          (SELECT count(*) FROM data.speech_jobs WHERE content_id=%(id)s AND version=1) voices,
          (SELECT count(*) FROM data.content_transcripts t JOIN data.content_objects o ON o.id=t.object_id
            WHERE o.content_id=%(id)s AND o.version=1 AND t.input_content_version=1) transcripts,
          (SELECT count(*) FROM data.analysis_manifests WHERE content_id=%(id)s AND version=1) manifests,
          (SELECT count(*) FROM data.analysis_tasks t JOIN data.analysis_manifests a ON a.id=t.manifest_id
            WHERE a.content_id=%(id)s AND a.version=1) jobs""",
        {"id": str(cid)},
    )
    return dict(db.fetchone())


def offline(call):
    """Deterministic test double. Exercise both the map and the final numbering protocol."""
    require(call.kind == "text" and not call.parts, "unexpected_media")
    items = json.loads(call.prompt.rsplit("\n", 1)[1])["evidence"]
    chosen = {}
    for item in items:
        if not item.get("uncertainty"):
            chosen.setdefault(item["kind"], item["n"])
    return Answer(
        model=call.model,
        provider="fixture",
        content=json.dumps(
            {"points": [{"n": n, "type": "reported_fact"} for n in list(chosen.values())[:6]]}
        ),
        usage={"prompt_tokens": 0, "completion_tokens": 0},
    )


def verify_selectors(material, dispatch=offline):
    """Validate that every citation points to an eligible, literal excerpt."""
    output = manual_summary.summarize(material, dispatch)
    origins = {u["id"]: u for u in material.units}
    anchors = [a for c in output["citations"] for a in c["sources"]]
    require(anchors and all(a["evidence_id"] in origins for a in anchors), "orphan")
    require(
        all(
            c["type"] == "uncertainty"
            or any(
                c["text"].removeprefix("作者观点为“").removesuffix("”。").rstrip("。")
                in origins[a["evidence_id"]]["text"]
                for a in c["sources"]
            )
            for c in output["citations"]
        ),
        "nonliteral",
    )
    return {
        "summary_chars": len(output["summary"]),
        "claims": len(output["citations"]),
        "sources": len(anchors),
        "cited": dict(Counter(a["kind"] for a in anchors)),
        "state": output["coverage_detail"]["state"],
    }


def target(db, scope, sample):
    page, oid, size = TARGETS[sample]
    require(scope.allow_images, "image_denied")
    refs = manual_image.ordered_images(scope.manifest, [page])
    require(len(refs) == 1 and str(refs[0].object_id).startswith(oid), "image_changed")
    asset = ai_media.get_asset(db, scope.manifest, refs[0])
    require(len(ai_media.read_image(asset)) == size, "image_size_changed")
    return refs[0], asset


def review(sample):
    """Inspect one selected version. Reject a writable DB, wildcard scope or any paid switch."""
    require(
        os.getenv("DP_MM_ALLOW_PAID") == "false"
        and os.getenv("DP_MM_AUTO_UPGRADE") == "false"
        and os.getenv("DP_MM_NATIVE_VIDEO") == "false"
        and os.getenv("DP_MM_MEDIA_API") == "false",
        "cloud_must_be_off",
    )
    with database() as db:
        row, actor, cid = identify(db, sample)
        require(
            os.getenv("DP_MM_ALLOWLIST") == f"{row['source_id']}/{cid}/1", "exact_scope_required"
        )
        before = counts(db, cid)
        old = result(cid, 1, actor)
        report = {
            "sample": sample,
            "body": row["chars"],
            "old_summary": len(old.get("summary") or ""),
            "counts": before,
            "cloud_calls": 0,
        }
        try:
            scope = manual_evidence.capture(db, actor, cid, 1)
        except HTTPException as e:
            require(
                sample == "ba0699a5"
                and e.status_code == 403
                and e.detail == "retention_not_allowed",
                "unexpected_denial",
            )
            require(not old["can_generate"] and before == counts(db, cid), "blocked_state_changed")
            return {**report, "state": "denied", "http": 403, "media_reads": 0}
        require(sample != "ba0699a5", "unexpected_x_grant")
        m = scope.manifest
        status = manual_jobs.status(db, scope)
        require(not status["automatic"], "manual_off_required")
        expected = SAMPLES[sample][2]
        pages = [
            b for b in m.blocks if b["block_kind"] == "image" and b["availability"] != "excluded"
        ]
        require(expected is None or len(pages) == expected, "page_count")
        require(all(p["availability"] == "ready" for p in pages), "unavailable_page")
        if sample == "981a3072":
            require(
                [b["declared_ref"] for b in pages]
                == [b["ref"] for b in row["layout"] if b.get("ref")],
                "inline_order",
            )
        if sample == "3ac75d9a":
            require(
                [b["object_id"] for b in pages]
                == [
                    str(content_asset_id("xiaohongshu", str(cid), 1, "image", i)) for i in range(20)
                ],
                "gallery_order",
            )
        if sample in TARGETS:
            target(db, scope, sample)
            report["verified_page"] = TARGETS[sample][0]
        opts = manual_plan.Options(pages=[TARGETS[sample][0]] if sample in TARGETS else [])
        plan = manual_plan.estimate(db, scope, opts).data
        require(
            plan["blocked"] == "manual_cloud_disabled" or not plan["actions"], "paid_entry_open"
        )
        material = manual_evidence.collect(db, scope)
        report.update(
            layout=m.layout,
            pages=len(pages),
            units=dict(Counter(u["kind"] for u in material.units)),
            planned=plan["actions"],
            reused=plan["reused_videos"],
            gaps=len(material.coverage["gaps"]),
        )
        if sample == "d844a85f":
            stats = material.coverage["videos"][0]["coverage"]
            require(
                plan["reused_videos"] == 1
                and not scope.allow_native
                and not stats["visual_windows"]
                and stats["speech_segments"] == 12
                and stats["visual_segments"] == 12,
                "video_reuse",
            )
            report["video"] = {
                k: stats[k]
                for k in ("origin", "last_speech_ms", "last_visual_ms", "duration_known")
            }
        if material.units:
            report["offline"] = verify_selectors(material)
        else:
            require(sample == "3ac75d9a" and plan["new_images"] == 1, "missing_inputs")
        require(
            before == counts(db, cid)
            and result(cid, 1, actor).get("summary") == old.get("summary"),
            "original_changed",
        )
        report["state"] = "verified"
        return report


if __name__ == "__main__":
    if os.getenv("DP_G8_REVIEW") != "read-only" or len(sys.argv) != 2 or sys.argv[1] not in SAMPLES:
        raise SystemExit("Select one approved v1 sample in read-only mode")
    if os.getenv("DP_ENV") != "local" or os.getenv("DP_LOCAL_DEV_ENABLED") != "1":
        raise SystemExit("Requires the local review environment")
    os.environ["DP_G8_OPERATOR"] = os.environ["DP_LOCAL_DEV_MEMBER"]
    with database() as db:
        row, actor, cid = identify(db, sys.argv[1])
        os.environ["DP_MM_ALLOWLIST"] = f"{row['source_id']}/{cid}/1"
        os.environ["DP_MM_MODE"] = "manual_allowlist"
    print("G8", json.dumps(review(sys.argv[1]), ensure_ascii=True))
