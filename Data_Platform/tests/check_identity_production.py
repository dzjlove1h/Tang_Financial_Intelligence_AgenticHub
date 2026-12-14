"""Check production-mode cookies and fail-closed authorization on an isolated network."""

import os
from uuid import uuid4

from app.identity import provision
from tests.check_identity import Client, company


def verify() -> None:
    """Use a test TLS terminator origin. No request leaves the Compose network."""
    if not os.getenv("IDENTITY_TEST_PROJECT", "").startswith("tang-acceptance-"):
        raise RuntimeError("Isolated Compose project required")
    if os.environ.get("DP_ENV") != "production":
        raise RuntimeError("Production configuration required")
    public = "https://members.example.test"
    guest = Client()
    guest.call("sources", status=401)
    guest.call("deepseek/models", status=401)
    key = provision("production-test-" + uuid4().hex, "Legacy", "admin")
    guest.call("sources", status=401, headers={"Authorization": "Bearer " + key})
    guest.call("auth/login", dict(org_code="other", login="no-user", password="invalid"), 403)
    _, _, _, admin, _ = company(origin=public)
    assert "__Host-tang_session=" in admin.headers["Cookie"]
    assert "Secure" in admin.last_cookie and "Domain=" not in admin.last_cookie
    admin.call("sources")
    admin.call("auth/logout", {}, 403, headers={"Origin": "http://127.0.0.1"})
    admin.call("auth/logout", {})
    admin.call("sources", status=401)
    print(
        "PASS production origin, Secure host cookie, no anonymous, no shared legacy or preview fallback"
    )


if __name__ == "__main__":
    verify()
