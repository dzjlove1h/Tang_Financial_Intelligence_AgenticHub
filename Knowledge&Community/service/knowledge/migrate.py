"""Apply only knowledge migrations. Idempotent and independent of dp_meta."""

import hashlib
import os
from pathlib import Path

from app.db import database


def upgrade() -> None:
    """Run under the offline migration account. Raise on history or schema mismatch."""
    with database() as db:
        db.execute("SET LOCAL lock_timeout='5s'")
        db.execute("SELECT pg_advisory_xact_lock(731021)")
        db.execute("SELECT to_regclass('identity.login_sessions') AS auth")
        if not db.fetchone()["auth"]:
            raise RuntimeError("Install Data_Platform migration 033 first")
        for role, mode in [("kn_owner", "NOLOGIN"), ("kn_app", "LOGIN")]:
            db.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=%s", (role,))
            prior = db.fetchone()
            if prior and any(prior.values()):
                raise RuntimeError("Unsafe knowledge database role")
            if not prior:
                db.execute(f"CREATE ROLE {role} {mode} NOINHERIT")
        db.execute("ALTER ROLE kn_app PASSWORD %s", (os.environ["KNOWLEDGE_DB_PASSWORD"],))
        db.execute("GRANT USAGE ON SCHEMA identity TO kn_owner")
        db.execute("GRANT REFERENCES(org_id,user_id) ON identity.memberships TO kn_owner")
        db.execute("CREATE SCHEMA IF NOT EXISTS knowledge AUTHORIZATION kn_owner")
        db.execute("CREATE SCHEMA IF NOT EXISTS community AUTHORIZATION kn_owner")
        db.execute("SET LOCAL ROLE kn_owner")
        db.execute("""CREATE TABLE IF NOT EXISTS knowledge.migrations(
            name text PRIMARY KEY,sha256 text NOT NULL,applied_at timestamptz NOT NULL DEFAULT now())""")
        for idx, path in enumerate(sorted(Path("/srv/knowledge_sql").glob("*.sql")), 1):
            raw = path.read_bytes().replace(b"\r\n", b"\n")
            digest = hashlib.sha256(raw).hexdigest()
            if not path.name.startswith(f"{idx:03}_"):
                raise ValueError("Non-contiguous migration")
            db.execute("SELECT sha256 FROM knowledge.migrations WHERE name=%s", (path.name,))
            prior = db.fetchone()
            if prior:
                if digest != prior["sha256"]:
                    raise ValueError("Migration checksum changed")
                continue
            db.execute(raw.decode())
            db.execute(
                "INSERT INTO knowledge.migrations(name,sha256) VALUES(%s,%s)", (path.name, digest)
            )
            print("Applied", path.name)


if __name__ == "__main__":
    upgrade()
