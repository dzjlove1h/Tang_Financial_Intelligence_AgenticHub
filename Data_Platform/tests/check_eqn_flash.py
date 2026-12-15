"""Run from Data_Platform with the API dependencies. No live requests or login."""

import time
import unittest
from concurrent.futures import Future
from datetime import timedelta
from unittest.mock import Mock

from app.flash.eqn import Page, PollError, RequestPage, _retry_after, parse_page
from app.flash.eqn_feed import EqnFeed
from app.flash.management import _eqn_status
from app.flash.models import Entry, normalize, options_for, utc
from app.flash.routing import EQN


def source(number=22777, age=5, channel="oi", **values):
    return dict(
        {
            "no": number,
            "channels": [channel],
            "zh": "异动",
            "en": "English",
            "time": (utc() - timedelta(minutes=age)).isoformat(timespec="milliseconds"),
            "url": f"https://eqn.news/monitor/{number}",
            "coins": [],
            "ai": {"analysis": "omit"},
        },
        **values,
    )


def page(*items, cursor=None, channel="oi"):
    return parse_page({"items": list(items), "next_cursor": cursor}, channel, utc(), '"test"')


class EqnTests(unittest.TestCase):
    def setUp(self):
        self.feed = EqnFeed(options_for("eqn", {}), None)
        self.addCleanup(self.feed.close)
        self.slot = self.feed.channels["oi"]
        self.save = Mock(return_value=1)
        self.request = RequestPage("oi")

    def apply(self, data, request=None):
        self.feed._apply(request or self.request, data, self.save)

    def test_source_fields_and_dedup(self):
        raw = source(channels=["other", "major", "oi", "oi"], zh=" ")
        a = page(raw).entries[0]
        msg = normalize("eqn", Entry.model_validate(a), utc())
        self.assertEqual(msg["body"], "English")
        self.assertEqual(msg["categories"], ["OI异动", "重大行情"])
        self.assertEqual(msg["message_key"], "id:22777")
        self.assertEqual(msg["key_basis"], "source_id")
        self.assertEqual(msg["importance_basis"], "not_provided")
        self.assertEqual(msg["time_precision"], "millisecond")
        self.assertFalse(msg["important"] or msg["time_inferred"])
        self.assertNotIn("ai", a)
        self.assertNotIn("coins", a)
        b = page(
            dict(raw, coins=[{"price": 234.56}], ai="dynamic", channels=["oi", "major"])
        ).entries[0]
        self.assertEqual(
            normalize("eqn", Entry.model_validate(b), utc())["content_hash"], msg["content_hash"]
        )
        self.assertNotEqual(
            normalize("eqn", Entry.model_validate(dict(b, body="修订")), utc())["content_hash"],
            msg["content_hash"],
        )

    def test_link_is_optional_and_must_match_identity(self):
        for link in (
            None,
            "https://eqn.news/monitor/22778",
            "https://eqn.news/monitor/22777?a=1",
            "https://eqn.news:443/monitor/22777",
            "https://eqn.news@other.test/monitor/22777",
        ):
            entry = page(source(url=link)).entries[0]
            self.assertTrue(entry["link_issue"])
            self.assertNotIn("link", entry)
            row = normalize("eqn", Entry.model_validate(entry), utc())
            self.assertEqual((row["external_id"], row["link"]), ("22777", None))

    def test_reject_malformed_without_skipping_valid_sibling(self):
        for raw in (
            source(no=True),
            source(no=0),
            source(time="2026-11-20T08:45:00"),
            source(zh=" ", en=None),
            source(channels=["main"]),
        ):
            with self.assertRaisesRegex(PollError, "eqn_invalid_entry"):
                self.apply(page(raw, source(123)))
            self.assertNotIn("latest_id", self.slot)
            self.assertEqual(len(self.save.call_args.args[1]), 1)
        for data in ({"items": {}}, {"items": [], "next_cursor": 123}, {}):
            with self.assertRaises(PollError):
                parse_page(data, "oi", utc())

    def test_ack_only_after_durable_page_and_continuation(self):
        self.save.side_effect = OSError("simulated disk error")
        with self.assertRaises(OSError):
            self.apply(page(source()))
        self.assertNotIn("latest_id", self.slot)
        self.assertFalse(self.feed.tags)
        self.save.side_effect = None
        self.apply(page(source(), cursor="opaque+cursor/1"))
        self.assertNotIn("latest_id", self.slot)
        self.assertNotIn("oi", self.feed.tags)
        self.assertEqual(self.slot["pending"]["before"], "opaque+cursor/1")
        self.apply(
            page(source(22770, 15), source(22000, 1600)),
            RequestPage("oi", "recovery", "opaque+cursor/1"),
        )
        self.assertEqual(self.slot["latest_id"], "22777")
        self.assertEqual(len(self.save.call_args.args[1]), 1)
        self.assertTrue(self.save.call_args.args[-1])
        self.assertNotIn("pending", self.slot)
        self.apply(page(source(), source(22770), source(22760, 1600)))
        self.assertFalse(self.save.call_args.args[-1])
        self.assertEqual(len(self.save.call_args.args[1]), 2)
        self.assertEqual(self.feed.tags["oi"], '"test"')

    def test_same_number_in_two_heads_keeps_both_labels(self):
        self.apply(page(source()))
        self.apply(page(source(channel="major"), channel="major"), RequestPage("major"))
        self.assertEqual(self.save.call_args.args[1][0]["channels"], ["oi", "major"])
        self.apply(page(source()))
        self.assertEqual(self.save.call_args.args[1][0]["channels"], ["oi", "major"])

    def test_cursor_loop_and_missing_anchor(self):
        self.apply(page(source(), cursor="next"))
        with self.assertRaisesRegex(PollError, "eqn_cursor_loop"):
            self.apply(
                page(source(22510, 10), cursor="next"), RequestPage("oi", "recovery", "next")
            )
        self.assertIn("gap", self.slot)
        self.apply(page(source()))
        with self.assertRaisesRegex(PollError, "eqn_anchor_missing"):
            self.apply(page(source(23000, 1), source(22000, 20)))
        self.assertEqual(self.slot["latest_id"], "22777")
        self.assertNotIn("pending", self.slot)

    def test_conditional_and_empty_success(self):
        with self.assertRaisesRegex(PollError, "eqn_no_baseline"):
            self.apply(Page(utc(), 304, []))
        self.apply(page(source()))
        self.save.reset_mock()
        self.apply(Page(utc(), 304, []), RequestPage("oi", etag='"test"'))
        self.apply(page())
        self.assertEqual(self.slot["latest_id"], "22777")
        self.save.assert_not_called()

    def test_rate_limit_restart_and_inactivity(self):
        self.assertEqual(_retry_after("70"), 70)
        self.assertEqual(_retry_after("invalid"), 0)
        future = Future()
        future.set_exception(PollError("eqn_http_429", 70))
        self.feed.pending = self.request, future
        self.assertEqual(self.feed.receive(self.save), ("oi", None, "eqn_http_429"))
        self.assertIsNone(self.feed._select(time.monotonic() + 60))
        other = EqnFeed(self.feed.options, self.feed.state)
        self.addCleanup(other.close)
        self.assertIsNone(other._select(time.monotonic() + 60))
        self.assertEqual(
            _eqn_status({"checkpoint": other.state}, True)["channels"]["major"]["health"],
            "rate_limited",
        )
        self.feed.state.pop("limited_until")
        self.slot.update(
            last_success_at=utc().isoformat(),
            failures=0,
            published_at=(utc() - timedelta(hours=12)).isoformat(),
        )
        result = _eqn_status({"checkpoint": self.feed.state}, True)
        self.assertEqual(result["channels"]["oi"]["health"], "running")
        self.slot.update(last_success_at=(utc() - timedelta(seconds=61)).isoformat())
        self.assertEqual(
            _eqn_status({"checkpoint": self.feed.state}, True)["channels"]["oi"]["health"],
            "degraded",
        )

    def test_manual_window_ignores_empty_intervals_and_global_filters(self):
        self.feed.submit(
            {"id": "manual", "start_time": utc() - timedelta(minutes=10), "end_time": utc()}
        )
        for k in EQN:
            self.feed._manual(
                RequestPage(k, "manual"), page(source(5, 12, k), channel=k), self.save
            )
        self.save.assert_not_called()
        for key in EQN:
            self.assertNotIn("latest_id", self.feed.channels[key])
