"""Opt-in, real HTTP checks. Requires a disposable Compose stack with no unrelated jobs."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from tests import check_collectors


def operation() -> str:
    """Return a unique retry key."""
    return str(uuid4())


@unittest.skipUnless(os.getenv("DP_FOLLOW_LIVE") == "1", "Opt in to isolated real X checks")
class LiveFollowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        project = os.environ.get("COMPOSE_PROJECT_NAME", "")
        if not project.startswith("dp-013-live-"):
            raise RuntimeError("A disposable dp-013-live- Compose project is required")
        endpoint = subprocess.check_output(
            ["docker", "compose", "port", "api", "8000"], text=True
        ).strip()
        host, port = endpoint.rsplit(":", 1)
        if host != "127.0.0.1" or not port.isdecimal() or int(port) == 18761:
            raise RuntimeError("Only a dedicated loopback API is permitted")
        cls.base = "http://" + endpoint
        org = "Follow test " + operation()
        cls.admin = check_collectors.CollectorApiTests.identity(org, "admin")
        cls.member = check_collectors.CollectorApiTests.identity(org, "member")

    def request(self, path, body=None, *, expected=(200,), method=None, member=False):
        request = Request(
            self.base + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + (self.member if member else self.admin),
            },
        )
        try:
            response = urlopen(request, timeout=60)
        except HTTPError as exc:
            response = exc
        with response:
            self.assertIn(response.status, expected, path)
            return json.load(response)

    def test_follow_and_run(self):
        call = self.request
        self.assertFalse(call("/v2/follows")["items"])
        handle = os.environ.get("DP_FOLLOW_HANDLE", "charliebilello")
        candidates = []
        for locator in (handle, "@" + handle, "https://x.com/" + handle):
            data = call("/v2/accounts/search", {"platform": "x", "query": locator})
            self.assertEqual(data["external_status"], "ok")
            self.assertEqual(len(data["items"]), 1)
            candidates.append(data["items"][0])
        self.assertEqual(len({p["external_account_id"] for p in candidates}), 1)
        self.assertFalse(call("/v1/sources"))
        keys = [
            dict(candidate_id=p["candidate_id"], operation_id=operation(), storage_days=1)
            for p in candidates
        ]
        follow = "/v2/follows"
        call(follow, keys[0], member=True, expected=(404,))
        call(follow, keys[0], expected=(409,))
        call("/v1/collectors/x/settings", {"enabled": True}, method="PUT")
        call(follow, dict(keys[0], storage_days=None), expected=(409,))
        self.assertFalse(call("/v1/sources"))
        with ThreadPoolExecutor(4) as pool:
            responses = list(
                pool.map(lambda key: call(follow, key, expected=(200, 202)), [*keys, keys[0]])
            )
        self.assertEqual(responses[0], responses[-1])
        self.assertEqual(len({r["initial_job_id"] for r in responses}), 1)
        self.assertIsNotNone(responses[0]["initial_job_id"])
        call(follow, dict(keys[0], storage_days=2), expected=(409,))
        sid = responses[0]["source_id"]
        path = follow + "/" + sid
        old = "/v1/sources/" + sid
        self.assertEqual(len(call(old + "/collection-jobs")), 1)
        self.assertEqual(len(call(follow)["items"]), 1)
        call(path + "/status", member=True, expected=(404,))
        with tempfile.TemporaryDirectory() as out:
            cmd = [
                sys.executable,
                "-m",
                "scripts.run_collectors",
                "--platform",
                "x",
                "--once",
                "--output",
                out,
            ]
            subprocess.run(cmd, check=True, timeout=240)
            first = call(path + "/status")
            self.assertEqual(first["result"], "stored", first["reason_code"])
            cid = first["content_id"]
            self.assertEqual(call(path + "/contents")["items"][0]["id"], cid)
            article = call("/v2/contents/" + cid)
            self.assertEqual(article["version"], 1)
            self.assertTrue(article["body_text"] or article["ready_media_count"])
            call("/v2/contents/" + cid, member=True, expected=(404,))
            call(old + "/collection-jobs", {"operation_id": operation()}, expected=(202,))
            subprocess.run(cmd, check=True, timeout=240)
            second = call(path + "/status")
            self.assertEqual(
                (second["result"], second["content_id"], second["version"]), ("unchanged", cid, 1)
            )
        call(path + "/unsubscribe", {"operation_id": operation()})
        call(old + "/collection-jobs", {"operation_id": operation()}, expected=(409,))
        self.assertEqual(call(path + "/contents")["items"][0]["id"], cid)
        call(path + "/subscribe", {"operation_id": operation()}, expected=(201,))
        self.assertEqual(call(follow)["items"][0]["source_id"], sid)
