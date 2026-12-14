"""Version and selection boundary shared by the member reader and knowledge service."""

import unicodedata
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .anchors import Anchor, resolve_position, validate_original
from .article_detail import _blocks
from .contents import VISIBILITY
from .db import database
from .login import Account

router = APIRouter(prefix="/v2/contents", tags=["reading"])
MAX_INT = 2147483647


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paragraph_id: str = Field(pattern=r"^p[1-9][0-9]{0,8}$")
    start: int = Field(ge=0, le=MAX_INT, strict=True)
    end: int = Field(gt=0, le=MAX_INT, strict=True)
    selected_text: str | None = Field(None, max_length=20000)
    prefix: str | None = Field(None, max_length=200)
    suffix: str | None = Field(None, max_length=200)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    original_version: int = Field(ge=1, le=MAX_INT)
    segments: list[Part] = Field(min_length=1, max_length=100)
    key: str = Field("", max_length=80)


class Batch(BaseModel):
    target_version: int = Field(ge=1, le=MAX_INT)
    selections: list[Selection] = Field(min_length=1, max_length=100)


def documents(member: dict, keys: set[tuple[str, int]], *, text: bool = True) -> dict:
    """Read visible versions in one snapshot. Version zero means current. Omit hidden rows."""
    if not keys:
        return {}
    pairs = sorted(keys)
    with database() as db:
        db.execute("SET TRANSACTION READ ONLY")
        db.execute(
            f"""
            SELECT c.id AS content_id,c.title,c.author_name,c.platform,c.version AS latest,
                   wanted.ver AS wanted,v.version,
                   CASE WHEN %s AND v.body_erased_at IS NULL AND data.body_visible(c.source_id,c.id,v.version)
                     THEN v.snapshot END AS document
            FROM unnest(%s::uuid[],%s::int[]) AS wanted(id,ver)
            JOIN data.contents c ON c.id=wanted.id
            JOIN data.content_versions v ON v.content_id=c.id AND v.version=coalesce(nullif(wanted.ver,0),c.version)
            WHERE c.status='active' AND {VISIBILITY}""",
            (
                text,
                [k[0] for k in pairs],
                [k[1] for k in pairs],
                member["org_id"],
                member["user_id"],
            ),
        )
        rows = db.fetchall()
    result = {}
    for row in rows:
        snapshot = row.pop("document")
        row["paragraphs"] = {}
        if snapshot:
            _, blocks = _blocks(snapshot.get("body_text") or "", snapshot.get("reading_layout"), [])
            row["paragraphs"] = {
                b.id: b.text
                for b in blocks
                if b.type == "paragraph" and b.text.strip() and b.style != "divider"
            }
        result[(row["content_id"], row.pop("wanted"))] = row
    return result


def article(member: dict, content: str, version: int = 0, *, text: bool = False) -> dict:
    """Return a visible immutable version or raise 404."""
    key = (content, version)
    item = documents(member, {key}, text=text).get(key)
    if not item:
        raise HTTPException(404, "Article unavailable")
    return item


def _boundary(s: str, index: int) -> bool:
    if index == 0 or index == len(s):
        return True
    a, b = s[index - 1], s[index]
    if (
        "\u200d" in (a, b)
        or unicodedata.category(b).startswith("M")
        or 0x1F3FB <= ord(b) <= 0x1F3FF
    ):
        return False
    if 0x1F1E6 <= ord(b) <= 0x1F1FF:
        n = 0
        while index > n and 0x1F1E6 <= ord(s[index - n - 1]) <= 0x1F1FF:
            n += 1
        return n % 2 == 0
    return True


def canonical(doc: dict, segments: list[Part]) -> list[dict]:
    """Check contiguous V2 segments and derive quotes from the version. Raise 403 or 422."""
    ps = doc["paragraphs"]
    if not ps:
        raise HTTPException(403, "No authorized text")
    keys = list(ps)
    if not segments or segments[0].paragraph_id not in ps:
        raise HTTPException(422, "Unknown paragraph")
    start = keys.index(segments[0].paragraph_id)
    if [p.paragraph_id for p in segments] != keys[start : start + len(segments)]:
        raise HTTPException(422, "Non-contiguous selection")
    out = []
    total = 0
    for i, p in enumerate(segments):
        s = ps[p.paragraph_id]
        if (
            not p.start < p.end <= len(s)
            or (i and p.start != 0)
            or (i < len(segments) - 1 and p.end != len(s))
            or not _boundary(s, p.start)
            or not _boundary(s, p.end)
        ):
            raise HTTPException(422, "Invalid selection boundary")
        total += p.end - p.start
        value = s[p.start : p.end]
        if total > 20000 or (p.selected_text is not None and p.selected_text != value):
            raise HTTPException(422, "Original text mismatch or selection too long")
        prefix = s[max(0, p.start - 32) : p.start]
        suffix = s[p.end : p.end + 32]
        check = Anchor(
            original_version=doc["version"],
            paragraph_id=p.paragraph_id,
            start=p.start,
            selected_text=value,
            prefix=prefix if p.prefix is None else p.prefix,
            suffix=suffix if p.suffix is None else p.suffix,
        )
        validate_original([{"id": p.paragraph_id, "text": s}], check)
        out.append(
            dict(
                paragraph_id=p.paragraph_id,
                start=p.start,
                end=p.end,
                selected_text=value,
                prefix=prefix,
                suffix=suffix,
            )
        )
    if not any(p["selected_text"].strip() for p in out):
        raise HTTPException(422, "Empty selection")
    return out


def positions(parts: list[dict]) -> list[dict]:
    """Strip every piece of article text before persisting coordinates."""
    return [{k: p[k] for k in ("paragraph_id", "start", "end")} for p in parts]


def _group(parts: list[dict], target: dict) -> tuple[str, list]:
    # Search the complete selection. Never pick isolated hits from unrelated paragraphs.
    ps = target["paragraphs"]
    stream = "".join(ps.values())
    quote = "".join(p["selected_text"] for p in parts)
    matches = []
    pos = stream.find(quote)
    while pos >= 0:
        end = pos + len(quote)
        if stream.endswith(parts[0]["prefix"], 0, pos) and stream.startswith(
            parts[-1]["suffix"], end
        ):
            matches.append((pos, end))
            if len(matches) > 1:
                return "ambiguous", []
        pos = stream.find(quote, pos + 1)
    if not matches:
        return "missing", []
    start, end = matches[0]
    base = 0
    ranges = []
    for pid, value in ps.items():
        a, b = max(0, start - base), min(len(value), end - base)
        if a < b:
            if not _boundary(value, a) or not _boundary(value, b):
                return "missing", []
            ranges.append(dict(paragraph_id=pid, start=a, end=b))
        base += len(value)
        if base >= end:
            break
    return "resolved", ranges


def match(original: dict | None, target: dict | None, segments: list[Part]) -> dict:
    """Resolve one group. Return no partial ranges or text from an unavailable version."""
    if not original or not target or not original["paragraphs"] or not target["paragraphs"]:
        return dict(
            status="restricted",
            ranges=[],
            segments=[],
            can_relink=bool(target and target["paragraphs"]),
        )
    try:
        parts = canonical(original, segments)
    except HTTPException:
        return dict(status="invalid", ranges=[], segments=[], can_relink=True)
    if original["version"] == target["version"]:
        status, ranges = "resolved", positions(parts)
    elif len(parts) == 1:
        part = parts[0]
        anchor = Anchor(original_version=original["version"], **part)
        hit = resolve_position(
            anchor,
            [{"id": k, "text": v} for k, v in target["paragraphs"].items()],
            target["version"],
        )
        status = hit.pop("status")
        if status == "resolved":
            line = target["paragraphs"][hit["paragraph_id"]]
            if not _boundary(line, hit["start"]) or not _boundary(line, hit["end"]):
                status = "missing"
        ranges = [hit] if status == "resolved" else []
        if status == "missing":
            status, ranges = _group(parts, target)
    else:
        status, ranges = _group(parts, target)
    return dict(status=status, ranges=ranges, segments=parts, can_relink=status != "resolved")


@router.post("/{content_id}/anchors/resolve-batch")
def resolve_batch(content_id: UUID, body: Batch, member: Account) -> dict:
    """Resolve several independent member selections for a pinned version, or raise 404."""
    cid = str(content_id)
    versions = {s.original_version for s in body.selections} | {body.target_version}
    if len(versions) > 32:
        raise HTTPException(422, "Too many versions")
    docs = documents(member, {(cid, v) for v in versions})
    target = docs.get((cid, body.target_version))
    if not target:
        raise HTTPException(404, "Article unavailable")
    return dict(
        version=target["version"],
        items=[
            dict(key=s.key, **match(docs.get((cid, s.original_version)), target, s.segments))
            for s in body.selections
        ],
    )
