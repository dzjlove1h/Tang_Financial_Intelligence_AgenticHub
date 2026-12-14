"""Exercise local development access without exposing a listener or requiring a key."""

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request

from app.auth import current_actor
from app.local_access import install_local_access, local_request


def request(peer="127.0.0.1", host="127.0.0.1:18761", **headers):
    return Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/v1/sources",
            "query_string": b"",
            "client": (peer, 1212),
            "headers": [(k.encode(), v.encode()) for k, v in {"host": host, **headers}.items()],
        }
    )


class LocalAccessTests(unittest.TestCase):
    def test_loopback_and_expected_bridge_only(self):
        gateway = "172.20.0.1"
        self.assertTrue(local_request(request(), gateway))
        self.assertTrue(local_request(request(gateway, origin="http://localhost:4173"), gateway))
        for rejected in (
            request("172.20.0.2"),
            request("192.0.2.1"),
            request(host="example.com"),
            request(origin="https://example.org"),
            request(origin="null"),
            request(**{"x-forwarded-for": "127.0.0.1"}),
            request(**{"sec-fetch-site": "cross-site"}),
            request(authorization="bad"),
        ):
            self.assertFalse(local_request(rejected, gateway))

    def test_disabled_by_default_and_no_role_elevation(self):
        api = FastAPI()
        with patch.dict(os.environ, {"DP_LOCAL_DEV_MEMBER": ""}):
            install_local_access(api)
            self.assertNotIn(current_actor, api.dependency_overrides)
        org, user = str(uuid4()), str(uuid4())
        with patch.dict(
            os.environ, {"DP_LOCAL_DEV_MEMBER": f"{org}/{user}", "DP_ENV": "production"}
        ):
            with self.assertRaises(RuntimeError):
                install_local_access(api)
        with patch.dict(
            os.environ,
            {
                "DP_LOCAL_DEV_MEMBER": f"{org}/{user}",
                "DP_ENV": "local",
                "DP_LOCAL_DEV_ENABLED": "1",
            },
        ):
            install_local_access(api)
        actor = api.dependency_overrides[current_actor]
        with patch("app.local_access.database") as db:
            cursor = db.return_value.__enter__.return_value
            cursor.fetchone.return_value = {"org_id": org, "user_id": user, "role": "member"}
            self.assertEqual(actor(request(), None).role, "member")
            self.assertEqual(cursor.execute.call_args.args[1], (org, user))
            for key in ("x-session-required", "x-session-id", "x-csrf-token"):
                with self.assertRaises(HTTPException) as denied:
                    actor(request(**{key: "1"}), None)
                self.assertEqual(denied.exception.status_code, 401)
            cursor.fetchone.return_value = None
            with self.assertRaises(HTTPException):
                actor(request(), None)
            with self.assertRaises(HTTPException):
                actor(request(authorization="broken"), None)
