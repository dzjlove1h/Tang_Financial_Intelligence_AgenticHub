"""Real cross-enterprise, grant rollback and revocation tests on the disposable stack only."""

import json
import subprocess
from uuid import UUID

from tests.check_community import BASE, CID, PORT, confirm, ref_article, snapshot
from tests.check_enterprise import Device
from tests.check_knowledge import login, require_replica, uid

CLONE = "tang-acceptance-knowledge0211214"


def sql(statement: str) -> str:
    """Only run the test controls on the explicitly named throwaway database."""
    return subprocess.check_output(
        [
            "docker",
            "exec",
            CLONE + "-db-1",
            "psql",
            "-XAtq",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "postgres",
            "-d",
            "platform",
            "-c",
            statement,
        ],
        text=True,
    ).strip()


def outsider() -> Device:
    """Create an independent enterprise and use its real login without logging any secret."""
    setup = """
import hashlib,json,secrets
from app.identity import provision
from app.cutover import bootstrap
from app.db import database
code='org-'+secrets.token_hex(12)
token=provision(code,'Owner','admin')
with database() as db:
    db.execute("select org_id,user_id from identity.memberships where key_hash=%s",(hashlib.sha256(token.encode()).hexdigest(),))
    org,user=db.fetchone().values()
pw=secrets.token_urlsafe()
bootstrap(org,user,code,'operator','Owner',pw)
print(json.dumps([code,pw]))
"""
    code, pw = json.loads(
        subprocess.check_output(
            [
                "docker",
                "compose",
                "-p",
                CLONE,
                "-f",
                "compose.yaml",
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "migrate",
                "python",
                "-",
            ],
            input=setup,
            text=True,
        )
    )
    device = Device(PORT)
    device.login(code, "operator", pw, "023 isolation")
    return device


def check():
    require_replica()
    devices = []
    try:
        devices.append(outsider())
        devices.extend(login(PORT, user) for user in ["reader.chen", "reader.lin"])
        stranger, a, b = devices
        posts = BASE + "posts"
        sid = a.request(BASE + f"articles/{CID}/permissions")["items"][0]["source_id"]
        marker = uid()
        body = ref_article(CID, sid)
        body["body"] = marker
        count = "SELECT count(*) FROM data.reference_grants"
        before = sql(count)
        packet = confirm(a, body)
        assert sql(count) == before
        # Force a failure *after* the grant insert. Fail only this exact draft on this test DB.
        constraint = "test_rollback_" + marker.replace("-", "")
        sql(
            f"ALTER TABLE community.posts ADD CONSTRAINT {constraint} CHECK(body<>'{UUID(marker)}') NOT VALID"
        )
        try:
            a.request(posts, packet, 500)
            assert sql(count) == before
        finally:
            sql(f"ALTER TABLE community.posts DROP CONSTRAINT {constraint}")
        created = a.request(posts, packet, 201)
        assert a.request(posts, packet, 201)["id"] == created["id"]
        assert int(sql(count)) == int(before) + 1
        print("PASS no grant on preview or failed transaction, exactly one after successful retry")
        pid = str(UUID(created["id"]))
        path = posts + "/" + pid
        grant = sql(f"SELECT grant_id FROM community.citations WHERE post_id='{pid}'")
        probe = "/v1/references/" + str(UUID(grant))
        assert b.request(probe + "/status")["available"]
        stranger.request(probe + "/status", expected=404)
        stranger.request(path, expected=404)
        stranger.request(path + "/comments", expected=404)
        stranger.request(path + "/hide", {}, 404)
        stranger.request(BASE + f"articles/{CID}/comments", expected=404)
        snapshot(stranger, dict(body="cannot see", kind="quote_post", quoted_post_id=pid), 404)
        assert stranger.request(posts)["items"] == []
        assert sql("SET ROLE dp_app; SELECT count(*) FROM community.posts") == "0"
        b.request(probe, expected=404, method="DELETE")
        a.request(probe, method="DELETE")
        assert not b.request(probe + "/status")["available"]
        assert b.request(path)["citation"] == {"state": "unavailable"}
        assert (
            sql(
                f"SELECT revoked_at IS NOT NULL AND snapshot='{{}}' FROM data.reference_grants WHERE id='{grant}'"
            )
            == "t"
        )
        assert marker == b.request(path)["body"]
        assert created["id"] not in json.dumps(b.request(BASE + f"articles/{CID}/related-posts"))
        print(
            "PASS independent organization, unset RLS, real V1 grant cancellation and snapshot purge"
        )
    finally:
        for device in devices:
            device.request("/v1/auth/logout", {})


if __name__ == "__main__":
    check()
