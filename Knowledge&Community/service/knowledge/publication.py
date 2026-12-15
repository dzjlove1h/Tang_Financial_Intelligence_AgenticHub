"""Preview and confirm only the public fields. No publication contains a private foreign key."""

import base64
import hmac
import io
import json
import os
import time
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.auth import Actor
from app.knowledge_access import MAX_INT, Part, article, canonical, documents, match
from app.references import QuoteRequest, authorized_snapshot, issue_reference, revoke_reference

from .activity import published
from .discussion import comment, event, first, post, root, sources, view
from .groups import audience
from .store import one, owner


class Text(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str = Field(min_length=1, max_length=5000)

    @field_validator("body")
    @classmethod
    def valid(cls, v):
        if not v.strip() or "\x00" in v:
            raise ValueError("Missing public text")
        return v.strip()


class Reply(Text):
    operation_id: UUID


class Draft(Text):
    kind: Literal[
        "original", "quote_article", "quote_highlight", "quote_post", "selection_comment", "text"
    ]
    audience: Literal["organization", "group"] = "organization"
    group_id: UUID | None = None
    content_id: UUID | None = None
    version: int | None = Field(None, ge=1, le=MAX_INT)
    source_id: UUID | None = None
    highlight_id: UUID | None = None
    highlight_revision: int | None = Field(None, ge=1)
    quoted_post_id: UUID | None = None
    segments: list[Part] | None = Field(None, min_length=1, max_length=100)
    image: str | None = Field(None, min_length=1, max_length=1600000)

    @model_validator(mode="after")
    def exact_fields(self):
        expected = {
            "original": set(),
            "text": {"content_id", "version"},
            "quote_post": {"quoted_post_id"},
            "quote_article": {"content_id", "version", "source_id"},
            "quote_highlight": {
                "content_id",
                "version",
                "source_id",
                "highlight_id",
                "highlight_revision",
            },
            "selection_comment": {"content_id", "version", "source_id", "segments"},
        }[self.kind]
        if self.audience == "group":
            expected.add("group_id")
        supplied = self.model_fields_set - {
            "operation_id",
            "preview_token",
            "body",
            "kind",
            "audience",
        }
        if self.kind == "original":
            supplied = supplied - {"image"}
        if supplied != expected or any(getattr(self, k) is None for k in expected):
            raise ValueError("Incorrect fields for this publication type")
        return self


class Publish(Draft):
    operation_id: UUID
    preview_token: str | None = Field(None, max_length=100, pattern=r"^[0-9]{10}\.[0-9a-f]{64}$")


def actor(member) -> Actor:
    return Actor(*owner(member), member["role"])


def _sign(*parts) -> bytes:
    raw = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    key = os.environ["KNOWLEDGE_DB_PASSWORD"].encode()
    return hmac.digest(key, ("community.v1/" + raw).encode(), "sha256")


def _draft(body):
    return body.model_dump(
        mode="json", exclude={"operation_id", "preview_token"}, exclude_none=True
    )


def _image(payload: str | None) -> bytes | None:
    if not payload:
        return None
    try:
        with Image.open(
            io.BytesIO(base64.b64decode(payload, validate=True)), formats=("JPEG", "WEBP", "PNG")
        ) as img:
            if img.width * img.height > 8000000 or getattr(img, "is_animated", False):
                raise ValueError
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1600, 1600))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=85)
            if out.tell() > 1500000:
                raise ValueError
            return out.getvalue()
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Invalid image") from exc


def _parts(private, member, draft, cid):
    if draft.kind == "selection_comment":
        if any(p.selected_text is None for p in draft.segments):
            raise HTTPException(422, "Missing public excerpt")
        return canonical(article(member, cid, draft.version, text=True), draft.segments)
    if draft.kind != "quote_highlight":
        return []
    h = one(private, "highlights", str(draft.highlight_id))
    if h["content_id"] != cid:
        raise HTTPException(404, "Private selection unavailable")
    if h["revision"] != draft.highlight_revision:
        raise HTTPException(412, "Highlight changed")
    private.execute(
        """SELECT version,segments FROM knowledge.anchors
        WHERE content_id=%s AND highlight_id=%s AND anchor_no=%s""",
        (cid, h["id"], h["anchor_no"]),
    )
    anchor = first(private)
    key, target = (cid, anchor["version"]), (cid, draft.version)
    docs = documents(member, {key, target})
    result = match(docs.get(key), docs.get(target), [Part(**s) for s in anchor["segments"]])
    if result["status"] != "resolved":
        raise HTTPException(409, "Resolve this selection first")
    return canonical(docs[target], [Part(**p) for p in result["ranges"]])


def prepare(
    db, private, member, draft: Draft, *, confirm=False
) -> tuple[dict, dict | None, bytes | None]:
    """Verify a preview, or issue one grant after explicit confirmation. No client-supplied snapshot."""
    cid, sid = str(draft.content_id), str(draft.source_id)
    policy_time = None
    request = None
    card = None
    gid = str(draft.group_id) if draft.group_id else None
    group = audience(db, member, gid)
    media = _image(draft.image)
    if draft.kind == "quote_post":
        p = post(db, str(draft.quoted_post_id), lock=True)
        if p["group_id"] and p["group_id"] != gid:
            raise HTTPException(403, "Cannot expand a group discussion")
        card = dict(
            kind="post",
            post_id=p["id"],
            body=p["body"],
            author=p["nickname"],
            published_at=p["created_at"],
        )
    elif draft.kind in ("quote_article", "quote_highlight", "selection_comment"):
        if not any(s["source_id"] == sid for s in sources(db, member, cid)):
            raise HTTPException(404, "Inaccessible citation source")
        parts = _parts(private, member, draft, cid)
        selection = {}
        if parts:
            length = sum(len(p["selected_text"]) for p in parts) + len(parts) - 1
            # Existing policy tightening uses end_offset-start_offset for the total allowance.
            selection = dict(
                paragraph_id=parts[0]["paragraph_id"] if len(parts) == 1 else "segments",
                start=parts[0]["start"] if len(parts) == 1 else 0,
                end=parts[0]["end"] if len(parts) == 1 else length,
            )
        request = QuoteRequest(
            operation_id=uuid4(),
            version=draft.version,
            reference_type="highlight" if parts else "article",
            **selection,
        )
        snapshot, policy = authorized_snapshot(db, actor(member), sid, cid, request, parts=parts)
        policy_time = policy["updated_at"]
        card = dict(kind=request.reference_type, **snapshot)
    elif draft.kind == "text":
        article(member, cid, draft.version)
    now = int(time.time())
    expiry = now + 300
    if confirm:
        if not draft.preview_token:
            raise HTTPException(428, "Preview required")
        expiry = int(draft.preview_token.split(".")[0])
    binding = [group["revision"]] if group else []
    signature = _sign(
        "preview",
        owner(member),
        member["session_id"],
        _draft(draft),
        card,
        policy_time,
        expiry,
        *binding,
    ).hex()
    token = f"{expiry}.{signature}"
    ref = None
    if confirm:
        if expiry <= now or not hmac.compare_digest(draft.preview_token, token):
            raise HTTPException(409, "Preview expired or changed")
        if request:
            grant = issue_reference(db, actor(member), sid, cid, request, snapshot)
            ref = dict(
                grant_id=grant["reference_id"],
                content_id=cid,
                version=draft.version,
                quoted_post_id=None,
            )
        elif draft.kind == "quote_post":
            ref = dict(
                grant_id=None,
                content_id=None,
                version=None,
                quoted_post_id=str(draft.quoted_post_id),
            )
    preview = dict(
        kind=draft.kind,
        body=draft.body,
        citation=card,
        group_id=gid,
        group_name=group["name"] if group else None,
        audience="group"
        if gid
        else "article_readers"
        if draft.kind in ("selection_comment", "text")
        else "organization",
        has_image=bool(media),
        preview_token=token,
        expires_at=expiry,
    )
    return preview, ref, media


def publish(
    db, private, member, draft: Publish | Reply, *, cid=None, pid=None, parent=None
) -> dict:
    """Append to exactly one thread, deduplicating retries before issuing a grant."""
    target = "comments" if cid or pid or parent else "posts"
    fingerprint = _sign(target, cid, pid, parent, _draft(draft))
    key = (*owner(member), str(draft.operation_id))
    db.execute(
        "SELECT * FROM community.operations WHERE org_id=%s AND author_id=%s AND operation_id=%s",
        key,
    )
    prior = db.fetchone()
    if prior:
        if not hmac.compare_digest(bytes(prior["fingerprint"]), fingerprint):
            raise HTTPException(409, "Operation reused")
        return view(db, member, target, prior["result_id"])
    ref = media = version = None
    gid = None
    if isinstance(draft, Publish):
        gid = str(draft.group_id) if draft.group_id else None
        if (
            cid
            and (cid != str(draft.content_id) or draft.kind not in ("text", "selection_comment"))
        ) or (not cid and draft.kind in ("text", "selection_comment")):
            raise HTTPException(422, "Invalid destination")
        if draft.kind != "text" or gid or draft.preview_token:
            _, ref, media = prepare(db, private, member, draft, confirm=True)
        version = draft.version
    uid = str(uuid4())
    fields = (*owner(member), uid, member["nickname"], draft.body)
    if target == "posts":
        db.execute(
            """INSERT INTO community.posts(org_id,author_id,id,nickname,body,kind,group_id)
                     VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (*fields, draft.kind, gid),
        )
        root(db, member, pid=uid, create=True)
        if media:
            db.execute(
                "INSERT INTO community.media(org_id,post_id,image) VALUES(%s,%s,%s)",
                (member["org_id"], uid, media),
            )
    else:
        if parent:
            previous = comment(db, member, parent, write=True)
            if previous["status"] != "published":
                raise HTTPException(409, "This comment was removed")
            thread = previous["thread_id"]
            gid = previous["group_id"]
            version = previous["content_version"]
        else:
            if cid:
                article(member, cid, version)
            elif pid:
                gid = post(db, pid, lock=True)["group_id"]
            thread = root(db, member, cid=cid, pid=pid, create=True)["id"]
        db.execute(
            """INSERT INTO community.comments(org_id,author_id,id,nickname,body,thread_id,
                     parent_id,kind,content_version,group_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (*fields, thread, parent, "selection" if ref else "text", version, gid),
        )
    if ref:
        db.execute(
            """INSERT INTO community.citations(org_id,post_id,comment_id,grant_id,content_id,version,quoted_post_id)
                   VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (
                member["org_id"],
                uid if target == "posts" else None,
                uid if target == "comments" else None,
                ref["grant_id"],
                ref["content_id"],
                ref["version"],
                ref["quoted_post_id"],
            ),
        )
    db.execute(
        """INSERT INTO community.operations(org_id,author_id,operation_id,fingerprint,result_id)
          VALUES(%s,%s,%s,%s,%s)""",
        (*key, fingerprint, uid),
    )
    event(db, member, target, uid, "published")
    published(db, member, target, uid, parent, pid, ref)
    return view(db, member, target, uid)


def remove(db, member, kind: str, uid: str, action: str) -> None:
    """Withdraw text, detach a citation, or hide an entry. Removed text cannot be restored."""
    if kind == "posts":
        db.execute("SELECT * FROM community.posts WHERE id=%s FOR UPDATE", (uid,))
        row = first(db)
        field = "post_id"
    elif kind == "comments":
        row = comment(db, member, uid, write=True)
        field = "comment_id"
    else:
        raise HTTPException(404)
    if action == "hidden":
        if member["role"] != "admin":
            raise HTTPException(403, "Administrator required")
    elif row["author_id"] != member["user_id"]:
        raise HTTPException(404, "Not your publication")
    if row["status"] != "published":
        return
    db.execute(
        f"""UPDATE community.citations SET detached_at=now() WHERE {field}=%s
                   AND detached_at IS NULL RETURNING grant_id""",
        (uid,),
    )
    ref = db.fetchone()
    if ref and ref["grant_id"]:
        if action == "hidden":
            # Hide is allowed to invalidate only the grant attached to this exact moderated item.
            db.execute(
                """UPDATE data.reference_grants SET snapshot='{}',revoked_at=coalesce(revoked_at,now())
                          WHERE id=%s AND issued_by=%s""",
                (ref["grant_id"], row["author_id"]),
            )
        else:
            revoke_reference(db, actor(member), ref["grant_id"])
    if action == "detached":
        if not ref:
            return
    else:
        clear = ",segments=NULL" if kind == "comments" else ""
        db.execute(
            f"""UPDATE community.{kind} SET body=NULL,status=%s,removed_at=now(){clear} WHERE id=%s""",
            (action, uid),
        )
        if kind == "posts":
            db.execute("DELETE FROM community.media WHERE post_id=%s", (uid,))
            db.execute(
                """UPDATE community.citations SET detached_at=now()
                WHERE quoted_post_id=%s AND detached_at IS NULL""",
                (uid,),
            )
    event(db, member, kind, uid, action)
