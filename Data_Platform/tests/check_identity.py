"""Run against an isolated, non-preview Compose network via scripts/check-local.ps1."""

import hashlib
import io
import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from uuid import uuid4

from PIL import Image

from app.cutover import bootstrap, transfer
from app.db import database
from app.identity import provision

ORIGIN = "http://127.0.0.1"


class Client:
    def __init__(self):
        self.headers = {"Origin": ORIGIN, "Host": "127.0.0.1", "Content-Type": "application/json"}

    def call(self, path, body=None, status=200, method=None, headers=None):
        """Exercise the HTTP server with this device's own cookie, never log request payloads."""
        conn = HTTPConnection("api", 8000, timeout=30)
        data = body if body is None or isinstance(body, bytes) else json.dumps(body)
        conn.request(
            method or ("GET" if body is None else "POST"),
            path if path.startswith("/") else "/v1/" + path,
            data,
            {**self.headers, **(headers or {})},
        )
        reply = conn.getresponse()
        raw = reply.read()
        conn.close()
        assert reply.status == status, (path, reply.status, status, reply.getheader("X-Request-ID"))
        cookie = reply.getheader("Set-Cookie")
        if cookie:
            self.last_cookie = cookie
            assert "HttpOnly" in cookie and "SameSite=lax" in cookie
            self.headers["Cookie"] = cookie.split(";")[0]
        if reply.getheader("Content-Type") == "image/webp":
            return raw
        return json.loads(raw) if raw else {}

    def login(self, code, name, password, label="Desktop", status=200):
        """Sign in and remember CSRF proof only in this instance."""
        row = self.call(
            "auth/login",
            dict(org_code=code, login=name, password=password, device_label=label),
            status,
        )
        if status == 200:
            self.headers["X-CSRF-Token"] = row["csrf_token"]
        return row


def company(origin=ORIGIN):
    code = "org-" + uuid4().hex
    key = provision(code, "Owner", "admin")
    with database() as db:
        db.execute(
            "SELECT org_id,user_id FROM identity.memberships WHERE key_hash=%s",
            (hashlib.sha256(key.encode()).hexdigest(),),
        )
        org, user = db.fetchone().values()
    secret = secrets.token_urlsafe()
    bootstrap(org, user, code, "operator", "Owner", secret)
    client = Client()
    client.headers["Origin"] = origin
    client.call("sources", status=401, headers={"Authorization": "Bearer " + key})
    assert client.login(code, "operator", secret)["user_id"] == user
    return org, user, code, client, secret


def verify():
    """Prove ownership, isolation, concurrent writes, account recovery and real device invalidation."""
    if not os.environ.get("IDENTITY_TEST_PROJECT", "").startswith("tang-acceptance-"):
        raise RuntimeError("Isolated Compose project required")
    org, user, code, admin, admin_secret = company()
    other = company()[3]
    guest = Client()
    guest.call("sources", status=401)
    guest.call("auth/session", status=401)
    guest.call("deepseek/models", status=401)
    guest.call(
        "auth/login",
        dict(org_code=code, login="operator", password=admin_secret),
        403,
        headers={"Origin": "https://example.invalid"},
    )
    admin.call(
        "admin/members/" + user,
        dict(status="disabled", reason="test"),
        409,
        "PATCH",
        {"If-Match": "2"},
    )
    admin.call("auth/reauthenticate", dict(current_password=admin_secret))
    source = dict(platform="x", handle=code, display_name="Migration", scope="personal")
    sid = admin.call("sources", source)["id"]
    doc = dict(
        platform="x",
        source_ref=sid,
        title="Shared article",
        body_text="Unique shared content",
        external_content_id="1",
        published_at="2026-12-01T00:00:00Z",
        retention_basis="Test fixture",
    )
    admin.call(f"sources/{sid}/inputs", dict(operation_id=str(uuid4()), document=doc))
    admin.call(f"sources/{sid}/sync", dict(operation_id=str(uuid4())))
    article = admin.call("contents")["items"][0]["id"]
    batch = str(uuid4())

    def migrate(mode, count=1):
        return transfer(org, user, batch, 1, count, mode, "012 test")["result"]

    assert migrate("check") == "check"
    try:
        transfer(org, user, batch, 1, 1, "apply", "012 test", "unverified-inventory")
        raise AssertionError("Expected fingerprint guard")
    except ValueError:
        pass
    try:
        migrate("apply", 2)
        raise AssertionError("Expected inventory guard")
    except ValueError:
        pass
    assert migrate("apply") == "apply" and migrate("apply") == "already_applied"
    assert migrate("revert") == "revert" and migrate("revert") == "already_reverted"
    assert admin.call("sources")[0]["scope"] == "personal"
    batch = str(uuid4())
    migrate("apply")
    devices = []
    for name in ("member.a", "member.b"):
        payload = dict(login=name, nickname=name)
        uid = admin.call("admin/members", payload, 201)["user_id"]
        admin.call("admin/members", payload, 409)
        route = f"admin/members/{uid}/tickets"
        ticket = admin.call(route, dict(purpose="activate"), 201)["ticket"]
        password = secrets.token_urlsafe()
        confirm = dict(ticket=ticket, new_password=password)
        guest.call("auth/activate", confirm, 204)
        guest.call("auth/activate", confirm, 422)
        client = Client()
        assert client.login(code, name, password)["role"] == "member"
        assert client.call("auth/session")["user_id"] == uid
        client.call("admin/members", status=403)
        client.call(f"sources/{sid}/actions/pause", {}, 403)
        assert client.call("/v2/contents/" + article)["id"] == article
        assert client.call(f"contents/{article}/versions/1")["id"] == article
        devices.append((client, uid, password))
    (a, aid, secret), (b, bid, _) = devices
    assert other.call("sources") == []
    other.call("/v2/contents/" + article, status=404)
    other.call(f"members/{aid}/profile", status=404)
    a.call(f"sources/{sid}/actions/subscribe", {}, 403, headers={"X-CSRF-Token": "invalid"})
    a.call(f"sources/{sid}/actions/subscribe", {})
    assert a.call("sources")[0]["subscribed"] and not b.call("sources")[0]["subscribed"]
    private = a.call("sources", {**source, "handle": uuid4().hex})["id"]
    assert private not in {r["id"] for r in b.call("sources") + admin.call("sources")}
    phone = Client()
    phone_id = phone.login(code, "member.a", secret, "Phone")["session_id"]
    assert len(a.call("auth/sessions")["items"]) == 2
    b.call("auth/sessions/" + phone_id, status=404, method="DELETE")
    a.call("me", dict(nickname="New"), 428, "PATCH")

    def rename(device):
        try:
            device.call("me", dict(nickname="New"), 200, "PATCH", {"If-Match": "1"})
            return True
        except AssertionError as error:
            assert error.args[0][1] == 412
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(rename, (phone, a))) == 1
    assert b.call("me")["nickname"] == "member.b"
    assert "login" not in b.call(f"members/{aid}/profile")
    png = io.BytesIO()
    Image.new("RGB", (16, 16)).save(png, "PNG")
    a.call(
        "me/avatar",
        png.getvalue(),
        200,
        "PUT",
        {"If-Match": "2", "Content-Type": "application/octet-stream"},
    )
    assert b.call(f"members/{aid}/avatar").startswith(b"RIFF")
    a.call("me/avatar", method="DELETE", headers={"If-Match": "3"})
    a.call("auth/sessions/" + phone_id, method="DELETE")
    phone.call("auth/session", status=401)
    a.call("sources", status=401, headers={"X-Session-ID": phone_id})
    a.call("sources", status=401, headers={"Authorization": "Bearer invalid"})
    phone.login(code, "member.a", secret)
    changed = secrets.token_urlsafe()
    a.call("auth/password/change", dict(current_password=secret, new_password=changed), 204)
    phone.call("auth/session", status=401)
    a.login(code, "member.a", secret, status=401)
    a.login(code, "member.a", changed)
    reset = admin.call(f"admin/members/{aid}/tickets", dict(purpose="reset"), 201)
    payload = dict(ticket=reset["ticket"], new_password=secret)
    guest.call("auth/password/reset", payload, 204)
    guest.call("auth/password/reset", payload, 422)
    a.call("auth/session", status=401)
    a.login(code, "member.a", secret)
    a.call("auth/logout-all", {})
    a.call("auth/session", status=401)
    a.login(code, "member.a", secret)
    row = next(m for m in admin.call("admin/members")["items"] if m["user_id"] == aid)
    admin.call(
        "admin/members/" + aid,
        dict(role="admin", reason="temporary"),
        200,
        "PATCH",
        {"If-Match": str(row["revision"])},
    )
    a.call("auth/session", status=401)
    assert a.login(code, "member.a", secret)["role"] == "admin"
    admin.call(
        "admin/members/" + aid,
        dict(role="member", reason="end access"),
        200,
        "PATCH",
        {"If-Match": str(row["revision"] + 1)},
    )
    a.call("admin/members", status=401)
    a.login(code, "member.a", secret)
    with database() as db:
        db.execute(
            "UPDATE identity.login_sessions SET idle_until=now()-interval '1 minute' WHERE user_id=%s",
            (aid,),
        )
    a.call("auth/session", status=401)
    admin.call(
        "admin/members/" + bid,
        dict(status="disabled", reason="test"),
        200,
        "PATCH",
        {"If-Match": "2"},
    )
    b.call("auth/session", status=401)
    events = admin.call("admin/audit-events?limit=100")["items"]
    assert {"login", "ownership_apply", "password_changed", "reset", "member_member_disabled"} <= {
        r["action"] for r in events
    }
    assert secret not in str(events)
    admin.call("auth/logout", {})
    admin.call("auth/session", status=401)
    print(
        "PASS 012 real API: two orgs, two members, private/shared data, recovery, avatar, sessions, conflict, migration replay + rollback"
    )


if __name__ == "__main__":
    verify()
