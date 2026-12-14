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
from app.reading import catalog

# One CLI argument, one exact version. No iterator over the library and no wildcard source.
SAMPLES = {
    "faf33966": ("wechat", 10387, 0),
    "faf45c42": ("wechat", 18301, 3),
    "d5d61ab4": ("x", 365, 0),
    "981a3072": ("wechat", 4693, 15),
    "7b8a193b": ("wechat", 4683, 11),
    "3ac75d9a": ("xiaohongshu", 0, 20),
    "ba0699a5": ("x", 413, 4),
    "d844a85f": ("douyin", 519, None),
}
VERSIONS = {name: {"faf45c42": 3, "d5d61ab4": 2}.get(name, 1) for name in SAMPLES}
APPROVED = {"7b8a193b": (4, "491f734dae27"), "3ac75d9a": (9, "c2bfe3cc84d0")}
TARGETS = {"7b8a193b": (9, "3623e507", 125495), "3ac75d9a": (9, "97590d36", 194161)}


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


def identify(db, sample):
    """Fail closed unless the configured operator owns this selected, active sample."""
    require(sample in SAMPLES, "unknown_sample")
    db.execute("SHOW transaction_read_only")
    require(db.fetchone()["transaction_read_only"] == "on", "read_only_required")
    db.execute(
        """SELECT c.id,c.source_id,s.org_id,m.user_id,m.role,c.platform,v.version,
             length(v.snapshot->>'body_text') AS chars,
             v.snapshot->'reading_layout'->'blocks' AS layout
          FROM data.contents c JOIN data.sources s ON c.source_id=s.id
          JOIN data.content_versions v ON v.content_id=c.id
          JOIN identity.memberships m ON m.org_id=s.org_id AND m.user_id=coalesce(s.owner_id,s.created_by)
          WHERE c.id BETWEEN %s::uuid AND %s::uuid AND v.version=%s AND m.status='active'
            AND s.business_status='active' AND c.status='active' AND v.body_erased_at IS NULL
            AND (s.scope='personal' OR m.role='admin') AND data.body_visible(s.id,c.id,v.version)
            AND (m.org_id::text || '/' || m.user_id::text)=%s LIMIT 2""",
        (
            sample + "0" * 24,
            sample + "f" * 24,
            VERSIONS[sample],
            os.environ.get("DP_G8_OPERATOR", ""),
        ),
    )
    rows = db.fetchall()
    require(len(rows) == 1, "snapshot_unavailable")
    row = rows[0]
    require((row["platform"], row["chars"]) == SAMPLES[sample][:2], "snapshot_changed")
    return row, Actor(row["org_id"], row["user_id"], row["role"]), UUID(str(row["id"]))


def counts(db, cid, version):
    db.execute(
        """SELECT
          (SELECT count(*) FROM data.content_processing_runs WHERE content_id=%(id)s AND input_content_version=%(version)s) runs,
          (SELECT count(*) FROM data.speech_jobs WHERE content_id=%(id)s AND version=%(version)s) voices,
          (SELECT count(*) FROM data.content_transcripts t JOIN data.content_objects o ON o.id=t.object_id
            WHERE o.content_id=%(id)s AND o.version=%(version)s AND t.input_content_version=%(version)s) transcripts,
          (SELECT count(*) FROM data.analysis_manifests WHERE content_id=%(id)s AND version=%(version)s) manifests,
          (SELECT count(*) FROM data.analysis_tasks t JOIN data.analysis_manifests a ON a.id=t.manifest_id
            WHERE a.content_id=%(id)s AND a.version=%(version)s) jobs""",
        {"id": str(cid), "version": version},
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
        "dropped": output["coverage_detail"]["dropped_claims"],
        "chunks": output["coverage_detail"]["chunks"],
        "claims": len(output["citations"]),
        "sources": len(anchors),
        "cited": dict(Counter(a["kind"] for a in anchors)),
        "state": output["coverage_detail"]["state"],
    }


def verify_original(sample, original, display):
    """Bind the approved file to its archive slot and its separate reader display index."""
    _, oid, _ = TARGETS[sample]
    position, fingerprint = APPROVED[sample]
    require(len(original) == 1, "page_changed")
    ref = original[0]
    require(
        str(ref.object_id).startswith(oid)
        and ref.sha256.startswith(fingerprint)
        and len(display) >= position
        and display[position - 1] == str(ref.object_id),
        "image_changed",
    )
    return ref


def target(db, scope, sample):
    page, _, size = TARGETS[sample]
    require(scope.allow_images, "image_denied")
    refs = manual_image.ordered_images(scope.manifest, [page])
    m = scope.manifest
    # Legacy grouped articles may sort by archive arrival or UUID, unlike the source array.
    rows = catalog(db, [{"id": m.content_id, "version": m.version}])
    display = [
        str(o["id"])
        for group in rows.values()
        for o in group
        if o["kind"] == "image"
        and (o.get("presentation") or {}).get("role") not in {"cover", "poster"}
    ]
    ref = verify_original(sample, refs, display)
    asset = ai_media.get_asset(db, m, ref)
    require(len(ai_media.read_image(asset)) == size, "image_size_changed")
    return ref, asset


def verify_video(db, scope, stats):
    """Distinguish archived rows from nonempty evidence without reopening the original video."""
    m = scope.manifest
    require(len(m.videos) == 1 and stats["origin"] == "legacy", "unexpected_video")
    db.execute(
        """SELECT s.kind,count(*) AS archived,
           count(*) FILTER(WHERE btrim(s.text)<>'') AS nonempty,
           min(s.start_ms) FILTER(WHERE btrim(s.text)='') AS first_blank_ms
           FROM data.content_transcript_segments s
           JOIN data.content_transcripts t ON t.id=s.transcript_id
           WHERE t.object_id=%s AND t.input_content_version=%s
             AND t.processing_status='succeeded' GROUP BY s.kind""",
        (next(iter(m.videos.values())), m.version),
    )
    rows = {r["kind"]: dict(r) for r in db.fetchall()}
    require(
        rows["speech"]["archived"] == rows["speech"]["nonempty"] == stats["speech_segments"] == 12
        and rows["frame"]["archived"] == 12
        and rows["frame"]["nonempty"] == stats["visual_segments"] == 11
        and rows["frame"]["first_blank_ms"] == 39000
        and stats["last_speech_ms"] == 548617
        and stats["last_visual_ms"] == 41000
        and not stats["duration_known"],
        "video_coverage_changed",
    )
    return rows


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
        version = row["version"]
        require(
            os.getenv("DP_MM_ALLOWLIST") == f"{row['source_id']}/{cid}/{row['version']}",
            "exact_scope_required",
        )
        before = counts(db, cid, version)
        old = result(cid, version, actor)
        report = {
            "sample": sample,
            "version": version,
            "body": row["chars"],
            "old_summary": len(old.get("summary") or ""),
            "counts": before,
            "cloud_calls": 0,
        }
        try:
            scope = manual_evidence.capture(db, actor, cid, version)
        except HTTPException as e:
            require(
                row["platform"] == "x"
                and e.status_code == 403
                and e.detail == "retention_not_allowed",
                "unexpected_denial",
            )
            require(
                not old["can_generate"] and before == counts(db, cid, version),
                "blocked_state_changed",
            )
            return {**report, "state": "denied", "http": 403, "media_reads": 0}
        require(row["platform"] != "x", "unexpected_x_grant")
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
                    str(content_asset_id("xiaohongshu", str(cid), version, "image", i))
                    for i in range(20)
                ],
                "gallery_order",
            )
        if sample in TARGETS:
            target(db, scope, sample)
            report["verified_page"] = TARGETS[sample][0]
            report["display_page"] = APPROVED[sample][0]
            require(
                any(
                    i["object_id"]
                    and i["object_id"].startswith(TARGETS[sample][1])
                    and i["page_no"] == TARGETS[sample][0]
                    for i in status["images"]
                ),
                "unmapped_selection",
            )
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
                and not stats["visual_windows"],
                "video_reuse",
            )
            report["archived"] = verify_video(db, scope, stats)
            report["video"] = {
                k: stats[k]
                for k in ("origin", "last_speech_ms", "last_visual_ms", "duration_known")
            }
        if material.units:
            report["offline"] = verify_selectors(material)
        else:
            require(sample == "3ac75d9a" and plan["new_images"] == 1, "missing_inputs")
        require(
            before == counts(db, cid, version)
            and result(cid, version, actor).get("summary") == old.get("summary"),
            "original_changed",
        )
        report["state"] = "verified"
        return report


if __name__ == "__main__":
    if os.getenv("DP_G8_REVIEW") != "read-only" or len(sys.argv) != 2 or sys.argv[1] not in SAMPLES:
        raise SystemExit("Select one approved sample version in read-only mode")
    if os.getenv("DP_ENV") != "local" or not os.getenv("DP_G8_OPERATOR"):
        raise SystemExit("Requires the local review environment and an explicit operator")
    with database() as db:
        row, actor, cid = identify(db, sys.argv[1])
        os.environ["DP_MM_ALLOWLIST"] = f"{row['source_id']}/{cid}/{row['version']}"
        os.environ["DP_MM_MODE"] = "manual_allowlist"
    print("G8", json.dumps(review(sys.argv[1]), ensure_ascii=True))
