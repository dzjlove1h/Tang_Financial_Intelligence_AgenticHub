"""Provision a local organization membership using the privileged migration service."""

import argparse
import hashlib
import secrets

from .db import database


def provision(org: str, name: str, role: str) -> str:
    token = secrets.token_urlsafe(32)
    with database() as cursor:
        cursor.execute(
            """INSERT INTO identity.organizations(name) VALUES (%s)
               ON CONFLICT(name) DO UPDATE SET name=excluded.name RETURNING id""",
            (org,),
        )
        org_id = cursor.fetchone()["id"]
        cursor.execute("INSERT INTO identity.users(name) VALUES (%s) RETURNING id", (name,))
        user_id = cursor.fetchone()["id"]
        cursor.execute(
            "INSERT INTO identity.memberships(org_id,user_id,role,key_hash) VALUES (%s,%s,%s,%s)",
            (org_id, user_id, role, hashlib.sha256(token.encode()).hexdigest()),
        )
    return token


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--role", choices=("member", "admin"), required=True)
    args = parser.parse_args()
    print(provision(args.org, args.name, args.role))
