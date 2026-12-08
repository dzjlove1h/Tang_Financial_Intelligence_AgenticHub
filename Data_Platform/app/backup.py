"""Pair a PostgreSQL snapshot with immutable S3 objects and verify an isolated restore."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from uuid import UUID

import psycopg2
from psycopg2 import sql
from psycopg2.extras import RealDictCursor

from . import object_store
from .db import database

ROOT = Path("/backup")
GC_LOCK = 731019


def counts(cursor) -> dict:
    cursor.execute("""SELECT schemaname,tablename FROM pg_tables
                   WHERE schemaname NOT IN ('pg_catalog','information_schema')
                   AND schemaname NOT LIKE 'pg_toast%' ORDER BY schemaname,tablename""")
    result = {}
    for row in cursor.fetchall():
        schema, table = row["schemaname"], row["tablename"]
        cursor.execute(
            sql.SQL("SELECT count(*) AS n FROM {}.{}").format(
                sql.Identifier(schema), sql.Identifier(table)
            )
        )
        result[f"{schema}.{table}"] = cursor.fetchone()["n"]
    return result


def hold() -> None:
    folder = ROOT / "objects"
    folder.mkdir(exist_ok=False)
    connection = psycopg2.connect(connect_timeout=5, cursor_factory=RealDictCursor)
    try:
        connection.autocommit = True
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", (GC_LOCK,))
        connection.set_session(isolation_level="REPEATABLE READ", readonly=True, autocommit=False)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_export_snapshot() AS snapshot, now() AS captured_at")
            point = cursor.fetchone()
            manifest = {
                "captured_at": point["captured_at"].isoformat(),
                "rows": counts(cursor),
                "objects": [],
            }
            cursor.execute(
                "SELECT id,object_key,sha256 FROM data.content_objects WHERE status='ready' ORDER BY id"
            )
            for row in cursor.fetchall():
                target = folder / str(UUID(row["id"]))
                object_store.client().download_file(
                    object_store.BUCKET, row["object_key"], str(target)
                )
                with target.open("rb") as obj:
                    if hashlib.file_digest(obj, "sha256").hexdigest() != row["sha256"]:
                        raise ValueError(f"Object checksum failed for {row['id']}")
                manifest["objects"].append(dict(row))
            (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            print(point["snapshot"], flush=True)
            if sys.stdin.readline().strip() != "dump-complete":
                raise RuntimeError("Database export interrupted")
    finally:
        connection.close()


def restore_objects() -> None:
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    with database() as cursor:
        if counts(cursor) != manifest["rows"]:
            raise ValueError("Restored table counts differ from the protected snapshot")
        cursor.execute(
            "SELECT id,object_key,sha256 FROM data.content_objects WHERE status='ready' ORDER BY id"
        )
        rows = [dict(r) for r in cursor.fetchall()]
        if rows != manifest["objects"]:
            raise ValueError("Restored object references differ")
        client = object_store.client()
        object_store.ensure_bucket()
        if client.list_objects_v2(Bucket=object_store.BUCKET, MaxKeys=1).get("KeyCount"):
            raise ValueError("Restore destination bucket is not empty")
        for row in rows:
            obj = ROOT / "objects" / str(UUID(row["id"]))
            with obj.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != row["sha256"]:
                    raise ValueError("Stored object checksum failed")
            client.upload_file(str(obj), object_store.BUCKET, row["object_key"])
            with client.get_object(Bucket=object_store.BUCKET, Key=row["object_key"])[
                "Body"
            ] as body:
                if hashlib.sha256(body.read()).hexdigest() != row["sha256"]:
                    raise ValueError("Restored object checksum failed")
        cursor.execute("""SELECT count(*) AS count FROM data.content_versions v JOIN data.contents c
                       ON c.id=v.content_id WHERE c.version=v.version AND c.body_text IS DISTINCT FROM v.snapshot->>'body_text'""")
        if cursor.fetchone()["count"]:
            raise ValueError("Restored canonical body/version mismatch")
    print(
        json.dumps(
            {
                "tables": len(manifest["rows"]),
                "rows": sum(manifest["rows"].values()),
                "objects": len(rows),
                "captured_at": manifest["captured_at"],
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("hold", "restore-objects"))
    if parser.parse_args().action == "hold":
        hold()
    else:
        restore_objects()
