import base64
import csv
import hashlib
import json
from io import BytesIO, StringIO
from uuid import NAMESPACE_URL, UUID, uuid5
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, HTTPException
from openpyxl import load_workbook
from pydantic import BaseModel, Field, ValidationError

from .auth import CurrentActor
from .db import database
from .sources import Scope, SourceInput, add_source, candidate_key, visible_source

router = APIRouter(prefix="/v1", tags=["source-management"])
PLATFORMS = {"小红书": "xiaohongshu", "微信公众号": "wechat", "X": "x", "抖音": "douyin"}


class ImportFile(BaseModel):
    filename: str = Field(max_length=256)
    base64_data: str = Field(min_length=1, max_length=3_000_000)
    scope: Scope


def read_rows(filename: str, raw: bytes) -> list[dict]:
    ext = filename.lower().rsplit(".", 1)[-1]
    if ext == "csv":
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig")))
        if not reader.fieldnames or "platform" not in reader.fieldnames:
            raise ValueError("CSV needs the template header")
        return list(reader)
    if ext == "json":
        doc = json.loads(raw.decode("utf-8-sig"))
        rows = []
        for name, group in doc["平台"].items():
            for record in group["账号"]:
                rows.append(
                    {
                        "platform": PLATFORMS[name],
                        "original_name": record.get("博主名称")
                        or record.get("公众号名称")
                        or record.get("用户名"),
                        "collection_name": record.get("采集名称") if name == "微信公众号" else None,
                        "handle": record.get("用户名")
                        or record.get("小红书号")
                        or record.get("账号标识"),
                    }
                )
        return rows
    if ext == "xlsx":
        with ZipFile(BytesIO(raw)) as archive:
            if sum(i.file_size for i in archive.infolist()) > 15_000_000:
                raise ValueError("Workbook exceeds 15 MB expanded")
        book = load_workbook(BytesIO(raw), read_only=True, data_only=True)
        try:
            sheet = book.worksheets[0]
            values = sheet.values
            headers = next(values, ())
            if "platform" not in headers:
                raise ValueError("First sheet needs the template header")
            rows = []
            for row in values:
                if len(rows) >= 2000:
                    raise ValueError("At most 2000 rows per import")
                rows.append(dict(zip(headers, row)))
            return rows
        finally:
            book.close()
    raise ValueError("Choose a JSON, CSV or XLSX file")


@router.post("/source-imports/{mode}")
def import_file(mode: str, upload: ImportFile, actor: CurrentActor) -> dict:
    if mode not in ("preview", "confirm"):
        raise HTTPException(404, "Unknown operation")
    if upload.scope == "organization" and actor.role != "admin":
        raise HTTPException(403, "Administrator required")
    try:
        raw = base64.b64decode(upload.base64_data, validate=True)
        rows = read_rows(upload.filename, raw)
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        BadZipFile,
        OSError,
    ) as error:
        raise HTTPException(422, "Invalid file or missing header") from error
    if not 0 < len(rows) <= 2000:
        raise HTTPException(422, "Choose a file with 1 to 2000 records")
    digest = hashlib.sha256(raw).hexdigest()
    seen = set()
    wechat_names: set[str] = set()
    result = []
    with database() as cursor:
        # File digests change even when only another platform was edited. Serialize the
        # name-only WeChat collision check with inserts for this organization.
        if mode == "confirm" and any(r.get("platform") == "wechat" for r in rows):
            cursor.execute("SELECT pg_advisory_xact_lock(731022,hashtext(%s))", (actor.org_id,))
        for number, row in enumerate(rows, 1):
            label = row.get("original_name")
            entry = {"row": number, "name": label, "action": "new", "source_id": None}
            result.append(entry)
            try:
                item = SourceInput(
                    platform=row.get("platform"),
                    display_name=label,
                    handle=row.get("handle") or None,
                    home_url=row.get("home_url") or None,
                    scope=upload.scope,
                    import_key=uuid5(NAMESPACE_URL, f"{digest}/{number}"),
                )
                display_label = item.display_name
                if item.platform == "wechat" and row.get("collection_name") is not None:
                    item = SourceInput(
                        **{**item.model_dump(), "display_name": row["collection_name"]}
                    )
                if row.get("scope") and row["scope"] != upload.scope:
                    raise ValueError("Row scope differs from selected scope")
            except (ValidationError, ValueError) as error:
                entry.update(action="invalid", reason=str(error).splitlines()[0])
                continue
            key = candidate_key(actor, item)
            identity = (item.platform, key)
            names = (
                {display_label, item.display_name}
                if item.platform == "wechat" and not item.handle and not item.home_url
                else set()
            )
            if identity in seen or names & wechat_names:
                entry.update(action="duplicate", reason="Repeated account identifier in this file")
                continue
            seen.add(identity)
            wechat_names.update(names)
            cursor.execute(
                """SELECT s.id FROM data.source_accounts a JOIN data.sources s ON s.account_id=a.id
                    WHERE a.platform=%s AND a.candidate_key=%s AND s.org_id=%s AND s.scope=%s
                      AND (s.scope='organization' OR s.owner_id=%s)""",
                (item.platform, key, actor.org_id, item.scope, actor.user_id),
            )
            existing = cursor.fetchone()
            if existing:
                entry.update(action="existing", source_id=existing["id"])
                continue
            if names:
                # A name is not proof of identity. Never merge, re-subscribe, or create
                # a second source just because a revised file generated a new key.
                cursor.execute(
                    """SELECT 1 FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
                       WHERE s.org_id=%s AND s.scope=%s AND (s.scope='organization' OR s.owner_id=%s)
                         AND a.platform='wechat' AND (a.display_name=ANY(%s) OR s.display_label=ANY(%s))
                       LIMIT 1""",
                    (actor.org_id, item.scope, actor.user_id, list(names), list(names)),
                )
                if cursor.fetchone():
                    entry.update(
                        action="duplicate", reason="Verify existing WeChat account identity"
                    )
                    continue
            if mode == "confirm":
                sid = add_source(cursor, actor, item)
                tags = [s.strip() for s in str(row.get("tags") or "").split("|") if s.strip()]
                cursor.execute(
                    "UPDATE data.sources SET category=%s,tags=%s,display_label=%s WHERE id=%s",
                    (row.get("category") or "其他", tags, display_label, sid),
                )
                entry.update(action="imported", source_id=sid)
    return {"mode": mode, "rows": result}


class SourceEdit(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=250)
    category: str | None = Field(default=None, min_length=1, max_length=120)
    tags: list[str] | None = Field(default=None, max_length=100)


@router.patch("/sources/{source_id}")
def edit(source_id: UUID, changes: SourceEdit, actor: CurrentActor) -> dict:
    with database() as cursor:
        visible_source(cursor, actor, source_id, write=True)
        cursor.execute(
            """UPDATE data.sources SET display_label=coalesce(%s,display_label),
                       category=coalesce(%s,category),tags=coalesce(%s,tags) WHERE id=%s""",
            (changes.display_name, changes.category, changes.tags, str(source_id)),
        )
    return {"status": "saved"}


class BatchCategory(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=120)


@router.post("/source-categories/batch")
def categorize(items: BatchCategory, actor: CurrentActor) -> dict:
    with database() as cursor:
        for sid in sorted(set(items.ids)):
            visible_source(cursor, actor, sid, write=True)
            cursor.execute(
                "UPDATE data.sources SET category=%s WHERE id=%s", (items.category, str(sid))
            )
    return {"updated": len(set(items.ids))}
