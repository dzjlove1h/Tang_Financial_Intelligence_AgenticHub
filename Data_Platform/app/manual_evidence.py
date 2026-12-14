"""G4. Governed, version-specific inputs over existing 035 checkpoints. No extra video store."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from psycopg2.extras import Json, execute_values

from . import manual_image, manual_video
from .ai_media import ImageRef, VideoRef, get_asset
from .ai_providers import DEFAULT_MODEL
from .analysis_manifest import Manifest, digest
from .auth import Actor
from .evidence_store import load_manifest
from .fusion_inputs import Material, assemble


@dataclass(frozen=True)
class Scope:
    manifest: Manifest
    allow_images: bool
    allow_transcript: bool
    allow_native: bool
    prior: dict[str, manual_video.Prior]

    @property
    def stamp(self) -> str:
        """Bind a job to actual permissions and prior evidence, independent of new image hits."""
        return digest(
            [
                self.manifest.fingerprint,
                self.manifest.policy_revision,
                self.allow_images,
                self.allow_transcript,
                self.allow_native,
                {
                    sha: digest([p.identity, p.events, p.duration_ms, p.partial])
                    for sha, p in self.prior.items()
                },
            ]
        )


def capture(db, actor: Actor, content: UUID, version: int, *, write: bool = False) -> Scope:
    """Authorize only the fixed summary purpose. A DeepSeek-only grant never authorizes GLM."""
    m = load_manifest(db, actor, content, version, write=write, video=True)
    return authorized_scope(db, m)


def authorized_scope(db, m: Manifest) -> Scope:
    """Check summary and per-media export rights on an already authorized manifest."""
    db.execute(
        """SELECT kind,export_allowed,deepseek_summary_allowed FROM data.retention_policies
        WHERE source_id=%s AND storage_allowed""",
        (m.source_id,),
    )
    policies = {p["kind"]: p for p in db.fetchall()}
    exports = {k for k, p in policies.items() if p["export_allowed"]}
    dedicated = policies.get("summary", {}).get("deepseek_summary_allowed", False)
    if not dedicated and not {"body", "summary"} <= exports:
        raise HTTPException(403, "summary_export_denied")
    transcript = dedicated or "transcript" in exports
    images = dedicated or {"image", "transcript"} <= exports
    native = {"video", "summary", "transcript"} <= exports
    return Scope(m, images, transcript, native, manual_video.existing(db, m) if transcript else {})


def image_recipe(m: Manifest) -> str:
    """Keep separate generations for policy, prompt and model revision changes."""
    return digest([manual_image.recipe(), m.policy_revision])


def hits(db, scope: Scope, *, rows: bool = False) -> dict[str, dict]:
    """Reuse a same-source result only through an unexpired binding, without writing on GET."""
    m = scope.manifest
    if not m.images or not scope.allow_images:
        return {}
    db.execute(
        """SELECT a.id,a.media_sha256,a.result_sha256,a.result_meta
        FROM data.media_analyses a
        WHERE a.source_id=%s AND a.media_sha256=ANY(%s::text[]) AND a.stage='image_vision'
          AND a.input_sha256=a.media_sha256 AND a.recipe_sha256=%s
          AND a.model_name=%s AND a.model_revision=%s
          AND EXISTS (SELECT 1 FROM data.analysis_bindings x JOIN data.analysis_blocks b ON b.id=x.block_id
             JOIN data.analysis_manifests am ON am.id=b.manifest_id
             WHERE x.analysis_id=a.id AND x.use_kind='image_vision' AND b.block_kind='image'
               AND b.availability='ready' AND am.policy_revision=%s
               AND (am.expires_at IS NULL OR am.expires_at>now()))""",
        (
            m.source_id,
            list(m.images),
            image_recipe(m),
            DEFAULT_MODEL,
            manual_image.revision(),
            m.policy_revision,
        ),
    )
    found = {r["media_sha256"]: {**r, "rows": []} for r in db.fetchall()}
    if found and rows:
        index = {str(r["id"]): r for r in found.values()}
        db.execute(
            """SELECT analysis_id,seq,kind,text,bbox,quality,structured FROM data.analysis_segments
           WHERE analysis_id=ANY(%s::uuid[]) ORDER BY analysis_id,seq LIMIT 100001""",
            (list(index),),
        )
        for i, row in enumerate(db.fetchall()):
            if i >= 100000:
                raise HTTPException(422, "too_many_segments")
            value = dict(row)
            index[str(value.pop("analysis_id"))]["rows"].append(value)
        for hit in found.values():
            if hit["result_sha256"] != digest([hit["result_meta"], hit["rows"]]):
                raise HTTPException(409, "image_evidence_changed")
    return found


def attach(db, scope: Scope, mid: str, found: dict[str, dict]) -> None:
    """Attach hits to the corresponding immutable blocks, including all repeated occurrences."""
    m = scope.manifest
    if not found or not scope.allow_images:
        return
    db.execute(
        """INSERT INTO data.analysis_bindings(block_id,analysis_id,source_id,media_sha256,use_kind)
        SELECT b.id,a.id,b.source_id,b.media_sha256,'image_vision'
        FROM data.analysis_blocks b JOIN data.media_analyses a USING (source_id,media_sha256)
        JOIN data.analysis_manifests am ON am.id=b.manifest_id
        WHERE b.manifest_id=%s AND am.manifest_sha256=%s AND am.policy_revision=%s
          AND am.source_id=%s AND b.block_kind='image' AND b.availability='ready'
          AND a.id=ANY(%s::uuid[]) AND a.stage='image_vision' AND a.recipe_sha256=%s
        ON CONFLICT DO NOTHING""",
        (
            mid,
            m.fingerprint,
            m.policy_revision,
            m.source_id,
            [str(hit["id"]) for hit in found.values()],
            image_recipe(m),
        ),
    )


def store(db, scope: Scope, mid: str, ref: ImageRef, result: manual_image.Vision) -> str:
    """Store one verified page in a locked, reauthorized transaction. Never overwrite a live hit."""
    m = scope.manifest
    if not scope.allow_images:
        raise HTTPException(403, "image_export_denied")
    get_asset(db, m, ref)
    db.execute(
        """SELECT 1 FROM data.analysis_manifests WHERE id=%s AND manifest_sha256=%s
        AND policy_revision=%s AND source_id=%s AND (expires_at IS NULL OR expires_at>now()) FOR UPDATE""",
        (mid, m.fingerprint, m.policy_revision, m.source_id),
    )
    if not db.fetchone():
        raise HTTPException(409, "stale_manifest")
    sha = ref.sha256
    prior = hits(db, scope).get(sha)
    if prior:
        attach(db, scope, mid, {sha: prior})
        return str(prior["id"])
    # Only an expired checkpoint with the exact same recipe can occupy this key.
    db.execute(
        """DELETE FROM data.media_analyses a
        WHERE source_id=%s AND media_sha256=%s AND input_sha256=media_sha256
          AND stage='image_vision' AND recipe_sha256=%s AND NOT EXISTS
          (SELECT 1 FROM data.analysis_bindings x JOIN data.analysis_blocks b ON b.id=x.block_id
           JOIN data.analysis_manifests m ON m.id=b.manifest_id WHERE x.analysis_id=a.id
           AND (m.expires_at IS NULL OR m.expires_at>now()))""",
        (m.source_id, sha, image_recipe(m)),
    )
    records = [{k: v for k, v in r.items() if k != "confidence"} for r in result.rows]
    db.execute(
        """INSERT INTO data.media_analyses(source_id,media_sha256,stage,recipe_sha256,
        input_sha256,model_name,model_revision,result_sha256,result_meta)
        VALUES(%s,%s,'image_vision',%s,%s,%s,%s,%s,%s) RETURNING id""",
        (
            m.source_id,
            sha,
            image_recipe(m),
            sha,
            DEFAULT_MODEL,
            manual_image.revision(),
            digest([result.meta, records]),
            Json(result.meta),
        ),
    )
    aid = str(db.fetchone()["id"])
    if records:
        execute_values(
            db,
            """INSERT INTO data.analysis_segments
             (analysis_id,seq,kind,text,bbox,quality,structured) VALUES %s""",
            [
                (
                    aid,
                    r["seq"],
                    r["kind"],
                    r["text"],
                    Json(r["bbox"]),
                    r["quality"],
                    Json(r["structured"]),
                )
                for r in records
            ],
        )
    attach(db, scope, mid, {sha: {"id": aid}})
    return aid


def collect(db, scope: Scope, visual: list[tuple[VideoRef, list[dict]]] | None = None) -> Material:
    """Join live image checkpoints and pre-existing video results in the version's original order."""
    m = scope.manifest
    files = hits(db, scope, rows=True) if scope.allow_transcript else {}
    supplements = {}
    for ref, events in visual or []:
        if not scope.allow_native or m.videos.get(ref.sha256) != str(ref.object_id):
            raise HTTPException(403, "video_export_denied")
        supplements.setdefault(ref.sha256, []).append((ref, events))
    videos = {
        sha: manual_video.merge(scope.prior.get(sha), supplements.get(sha, [])) for sha in m.videos
    }
    media = {}
    for b in m.blocks:
        if b["availability"] != "ready" or b["block_kind"] not in ("image", "video"):
            continue
        index = files if b["block_kind"] == "image" else videos
        if source := index.get(b["media_sha256"]):
            media[(b["block_kind"], str(b["object_id"]))] = {**source, "manual": True}
    db.execute(
        """SELECT v.snapshot,c.author_name FROM data.content_versions v
        JOIN data.contents c ON c.id=v.content_id WHERE v.content_id=%s AND v.version=%s
        AND v.body_erased_at IS NULL AND c.status='active' AND data.body_visible(c.source_id,c.id,v.version)""",
        (m.content_id, m.version),
    )
    row = db.fetchone()
    if not row:
        raise HTTPException(404, "version_unavailable")
    return assemble(m, row["snapshot"], row["author_name"], media)
