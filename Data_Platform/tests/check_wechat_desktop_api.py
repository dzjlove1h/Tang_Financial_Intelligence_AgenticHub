"""Container-side desktop queue and recovery policy tests. No network or real member data."""

import os
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import HTTPException

from app import browser_lookups, follows
from app import wechat_desktop as desktop
from app.auth import Actor
from scripts import run_collectors as worker


class DesktopQueueTests(unittest.TestCase):
    def setUp(self):
        self.scope = (str(uuid4()), str(uuid4()))
        self.actor = Actor(*self.scope, "admin")
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(browser_lookups, "gettempdir", return_value=root))
        self.enterContext(
            patch.dict(
                os.environ, DP_WECHAT_LOOKUP_MEMBER="/".join(self.scope), DP_WECHAT_DESKTOP="1"
            )
        )
        self.search = follows.Search(
            platform="wechat",
            mode="external",
            query="财经",
            match="wechat_client",
            operation_id=uuid4(),
        )

    def _search(self, **kwargs):
        return follows.search(self.search.model_copy(update=kwargs), self.actor)

    def _finish_search(self):
        self.assertEqual(self._search()["external_status"], desktop.PENDING)
        with desktop._box(self.scope) as box:
            job = desktop._claim(box)
            self.assertIsNone(desktop._claim(box))
            desktop._finish(
                box,
                self.scope,
                dict(
                    id=job["id"],
                    state="ok",
                    cards=[
                        dict(name="示例财经", issuer=issuer, bio="简介") for issuer in ("甲", "乙")
                    ],
                ),
            )
        return self._search(poll_only=True)["items"]

    def test_requires_opt_in_and_exact_member(self):
        with patch.dict(os.environ, DP_WECHAT_DESKTOP="0"), self.assertRaises(HTTPException) as e:
            self._search()
        self.assertEqual(e.exception.status_code, 403)
        with self.assertRaises(HTTPException) as e:
            follows.search(self.search, Actor(self.scope[0], str(uuid4()), "admin"))
        self.assertEqual(e.exception.status_code, 403)
        with desktop._box(self.scope) as box:
            self.assertIsNone(desktop._claim(box))

    def test_local_or_incomplete_request_never_queues(self):
        for wrong in (
            dict(mode="local"),
            dict(match="auto"),
            dict(operation_id=None),
            dict(query="https://example.org"),
            dict(platform="x"),
            dict(cursor=uuid4()),
        ):
            with self.assertRaises(HTTPException) as e:
                self._search(**wrong)
            self.assertEqual(e.exception.status_code, 422)
        with desktop._box(self.scope) as box:
            self.assertIsNone(desktop._claim(box))

    def test_polling_never_replays_expired_desktop_work(self):
        self._search()
        self.assertEqual(self._search(poll_only=True)["external_status"], desktop.PENDING)
        with self.assertRaises(HTTPException) as e:
            self._search(query="别的")
        self.assertEqual(e.exception.status_code, 409)
        with self.assertRaises(HTTPException) as e:
            self._search(operation_id=uuid4())
        self.assertEqual(e.exception.detail, "wechat_desktop_busy")
        with desktop._box(self.scope) as box:
            box.execute("UPDATE requests SET expires=0")
        with self.assertRaises(HTTPException) as e:
            self._search(poll_only=True)
        self.assertEqual(e.exception.status_code, 410)
        with desktop._box(self.scope) as box:
            self.assertIsNone(desktop._claim(box))

    def test_issuer_is_server_bound_and_failures_are_terminal(self):
        cards = self._finish_search()
        self.assertTrue(
            all(
                not c["can_request"] and c["subscribed"] is None and "candidate_id" not in c
                for c in cards
            )
        )
        key = UUID(cards[1]["wechat_choice_id"])
        select = follows.Resolve(platform="wechat", input="示例财经", wechat_choice_id=key)
        with self.assertRaises(HTTPException) as e:
            follows.resolve(select.model_copy(update=dict(input="篡改")), self.actor)
        self.assertEqual(e.exception.status_code, 409)
        self.assertEqual(follows.resolve(select, self.actor)["external_status"], desktop.PENDING)
        with desktop._box(self.scope) as box:
            job = desktop._claim(box)
            self.assertEqual(job["issuer"], "乙")
            with self.assertRaisesRegex(ValueError, "identity_mismatch"):
                desktop._finish(
                    box, self.scope, dict(id=str(key), state="ok", name=job["name"], issuer="甲")
                )
            desktop._finish(box, self.scope, dict(id=str(key), state="weixinmp_search_limited"))
            desktop._finish(box, self.scope, dict(id=str(key), state="ok"))
        self.assertEqual(
            follows.resolve(select, self.actor)["external_status"], "weixinmp_search_limited"
        )

    def test_unrecognized_errors_never_expose_window_details(self):
        self._search()
        with desktop._box(self.scope) as box:
            job = desktop._claim(box)
            desktop._finish(box, self.scope, dict(id=job["id"], state="private diagnostic"))
        self.assertEqual(self._search(poll_only=True)["external_status"], "weixinmp_refresh_failed")

    def test_restrictions_stop_while_transport_can_retry(self):
        for code in (
            "weixinmp_login_required",
            "weixinmp_verification_required",
            "weixinmp_search_limited",
            "weixinmp_redirect",
            "weixinmp_http_error",
        ):
            self.assertFalse(worker.failure("discovery", code)["retryable"])
        self.assertTrue(worker.failure("discovery", "weixinmp_request_failed")["retryable"])
