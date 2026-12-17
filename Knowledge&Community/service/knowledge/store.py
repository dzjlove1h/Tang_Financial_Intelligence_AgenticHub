"""One private transaction, one authenticated member. No request can specify an owner."""

import hashlib
import os
from contextlib import contextmanager
from uuid import uuid4

import psycopg2
from fastapi import HTTPException
from psycopg2.extras import RealDictCursor

from app.db import database
from app.session_store import require_current


@contextmanager
def transaction(member: dict, *, write: bool = False):
    """Set local RLS parameters, revalidate the session on writes and translate conflicts."""
    connection = psycopg2.connect(
        user="kn_app",
        password=os.environ["KNOWLEDGE_DB_PASSWORD"],
        cursor_factory=RealDictCursor,
        connect_timeout=4,
    )
    try:
        with connection, connection.cursor() as db:
            db.execute("SET LOCAL lock_timeout='4s'")
            db.execute("SET LOCAL statement_timeout='10s'")
            db.execute(
                "SELECT set_config('knowledge.org',%s,true),set_config('knowledge.member',%s,true)",
                owner(member),
            )
            if write:
                db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,21))",
                    ("/".join(owner(member)),),
                )
                with database(identity=True) as identity:
                    require_current(identity, member, shared=True)
                    yield db
                    connection.commit()
            else:
                yield db
    except (psycopg2.errors.UniqueViolation, psycopg2.errors.ForeignKeyViolation) as exc:
        raise HTTPException(409, "Folder name or linked resource conflict") from exc
    finally:
        connection.close()


def owner(member: dict) -> tuple[str, str]:
    """Return the organization and user from the verified session."""
    return member["org_id"], member["user_id"]


def one(db, table: str, uid: str, *, lock: bool = False) -> dict:
    """Fetch one private object or raise 404 even for administrators."""
    if table not in ("folders", "highlights", "bookmarks", "notes"):
        raise ValueError("Unknown record type")
    key = "content_id" if table == "bookmarks" else "id"
    db.execute(
        f"SELECT * FROM knowledge.{table} WHERE {key}=%s" + (" FOR UPDATE" if lock else ""), (uid,)
    )
    row = db.fetchone()
    if row is None:
        raise HTTPException(404, "Resource not found")
    return row


def check(row: dict, tag: str | None) -> None:
    """Reject missing or stale If-Match validators with 428 or 412."""
    if tag is None:
        raise HTTPException(428, "If-Match required")
    if tag != '"' + str(row["revision"]) + '"':
        raise HTTPException(412, "Stale revision")


def clean(row: dict) -> dict:
    """Return only client-facing resource fields."""
    return {k: v for k, v in row.items() if k not in {"org_id", "user_id", "segments", "public_id"}}


def reserve(
    db, member: dict, operation, kind: str, body, resource: str | None = None
) -> tuple[str, bool]:
    """Prevent duplicate creates even after deletion. Reject changed payloads with 409."""
    uid = resource or str(uuid4())
    if not operation:
        return uid, False
    digest = hashlib.sha256((kind + body.model_dump_json()).encode()).digest()
    db.execute(
        "SELECT request_hash,resource_id FROM knowledge.operations WHERE operation_id=%s",
        (str(operation),),
    )
    previous = db.fetchone()
    if previous:
        if bytes(previous["request_hash"]) != digest:
            raise HTTPException(409, "Operation does not match")
        return previous["resource_id"], True
    db.execute(
        """INSERT INTO knowledge.operations(org_id,user_id,operation_id,request_hash,resource_id)
        VALUES(%s,%s,%s,%s,%s)""",
        (*owner(member), str(operation), digest, uid),
    )
    return uid, False
