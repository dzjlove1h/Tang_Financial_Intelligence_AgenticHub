"""Erase expired text in intake, canonical copies and searchable versions atomically."""

from .db import database


def erase_due_text() -> bool:
    with database() as cursor:
        cursor.execute(
            """SELECT i.id,p.source_id,p.basis FROM data.manual_inputs i
               JOIN data.retention_policies p ON p.source_id::text=i.payload->>'source_ref'
               WHERE p.kind='body' AND i.body_erased_at IS NULL AND i.payload->>'body_text'<>''
                 AND (NOT p.storage_allowed OR i.imported_at+make_interval(days=>p.retention_days)<=now())
               ORDER BY i.imported_at LIMIT 1 FOR UPDATE OF i SKIP LOCKED"""
        )
        item = cursor.fetchone()
        if not item:
            return False
        cursor.execute(
            """UPDATE data.manual_inputs SET body_erased_at=now(),
                       payload=jsonb_set(payload,'{body_text}','""'::jsonb) WHERE id=%s""",
            (item["id"],),
        )
        cursor.execute(
            """UPDATE data.content_versions SET body_erased_at=now(),
                       snapshot=jsonb_set(snapshot-'reading_layout','{body_text}','""'::jsonb) WHERE input_id=%s
                       RETURNING content_id,version""",
            (item["id"],),
        )
        for version in cursor.fetchall():
            cursor.execute(
                "UPDATE data.contents SET body_text='' WHERE id=%s AND version=%s",
                (version["content_id"], version["version"]),
            )
        cursor.execute(
            """INSERT INTO data.governance_events(source_id,action,basis)
                       VALUES (%s,'body_erased',%s)""",
            (item["source_id"], item["basis"]),
        )
    return True
