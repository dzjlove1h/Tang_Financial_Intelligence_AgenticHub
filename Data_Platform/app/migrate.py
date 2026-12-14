import hashlib
import os
from pathlib import Path

from .db import database


def upgrade() -> None:
    """Apply new SQL files atomically and reject modified historical migrations."""
    directory = Path(__file__).resolve().parents[1] / "database" / "migrations"
    with database() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(731001)")
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = 'dp_app'")
        if not cursor.fetchone():
            cursor.execute("CREATE ROLE dp_app LOGIN")
        cursor.execute("ALTER ROLE dp_app PASSWORD %s", (os.environ["APP_DB_PASSWORD"],))
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = 'id_app'")
        if not cursor.fetchone():
            cursor.execute("CREATE ROLE id_app LOGIN")
        cursor.execute("ALTER ROLE id_app PASSWORD %s", (os.environ["IDENTITY_DB_PASSWORD"],))
        cursor.execute("CREATE SCHEMA IF NOT EXISTS dp_meta")
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS dp_meta.migrations "
            "(name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        for path in sorted(directory.glob("*.sql")):
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            cursor.execute("SELECT sha256 FROM dp_meta.migrations WHERE name = %s", (path.name,))
            previous = cursor.fetchone()
            if previous:
                if previous["sha256"] != digest:
                    raise ValueError(f"Migration checksum changed: {path.name}")
                continue
            cursor.execute(raw.decode("utf-8"))
            cursor.execute(
                "INSERT INTO dp_meta.migrations (name, sha256) VALUES (%s, %s)",
                (path.name, digest),
            )
            print(f"Applied {path.name}", flush=True)


if __name__ == "__main__":
    upgrade()
