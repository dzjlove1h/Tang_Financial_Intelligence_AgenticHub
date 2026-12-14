"""Offline transport and opt-in isolated PostgreSQL/RustFS tests for V1 link handoff."""

import json
import os
import threading
import unittest
from datetime import datetime
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
from uuid import uuid4

from scripts import run_wechat_links as host
from scripts import weixinmp_fast as fast
from scripts.wechat_identity import equivalent

ACCOUNT = "演示订阅号"
PAYLOAD = dict(
    account=ACCOUNT,
    title="演示文章",
    publishedAt="2026-12-09",
    url="https://mp.weixin.qq.com/s/OfflineTest",
    accountId="gh_fixture",
)
BODY = "财报读数和市场资料" * 20
LONG = "https://mp.weixin.qq.com/s?__biz=ABC&mid=32&idx=1&sn=foo"


class Offline(unittest.TestCase):
    def test_desktop_link_only_has_no_body_time_or_copy_calls(self):
        r = fast.LinkReader.__new__(fast.LinkReader)
        r.search = Mock(return_value=(1, [(1, ACCOUNT)]))
        r.click = Mock()
        r.ui_errors = ()
        r.types = Obj(TabItem="tab")
        r.element = Obj(NameProperty="name", AutomationIdProperty="id")
        r.wait = lambda read, *a, **kw: read()
        r.newest_card = Mock(
            return_value=(Obj(Current=Obj(Name="演示文章")), datetime(2026, 12, 9).date())
        )
        r.clickable_bounds = Mock(return_value=object())
        r.find = Mock(side_effect=[object(), Obj(Current=Obj(Name="演示文章"))])
        r.browser_pages = Mock(
            side_effect=[iter([(2, "profile")]), iter([]), iter([(3, "article")])]
        )
        r.value = lambda el: "?userName=gh_fixture" if el == "profile" else PAYLOAD["url"]

        def opening(click, locate, reason, owned):
            click()
            return locate()

        r.open_tab = opening
        r.close_tabs = Mock()
        r.copy_link = r.article_text = r.article_publication = Mock(side_effect=AssertionError)
        self.assertEqual(r.latest(ACCOUNT, ""), PAYLOAD)
        r.close_tabs.assert_called_once()
        r.copy_link.assert_not_called()

    def test_no_title_only_merging(self):
        a = dict(
            source_id="a",
            external_content_id="short",
            title="标题",
            published_at=datetime(2026, 1, 1, 3, 5, 10),
            body_text=BODY,
        )
        b = dict(
            a,
            external_content_id="A:2:1",
            published_at=datetime(2026, 1, 1, 3, 5, 20),
            body_text=BODY + "。",
        )
        self.assertTrue(equivalent(a, b))
        for changes in [
            dict(source_id="b"),
            dict(title="其他"),
            dict(body_text=BODY + "新增"),
            dict(external_content_id="another"),
            dict(published_at=datetime(2026, 1, 1, 3, 6)),
        ]:
            self.assertFalse(equivalent(a, {**b, **changes}))

    def test_overlapping_fetch_and_next_desktop(self):
        jobs = [
            dict(
                id=str(uuid4()),
                source_id=str(uuid4()),
                attempt=1,
                phase="discovery",
                collector_type="weixinmp_v1",
            )
            for _ in range(2)
        ]
        events = []
        fetch_started = threading.Event()
        second = threading.Event()

        def fetch(link, **_):
            fetch_started.set()
            self.assertTrue(second.wait(3))
            return {"readingPage": "fake"}

        def latest(*args, **kwargs):
            self.assertTrue(kwargs["link_only"] and kwargs["no_mouse"])
            if "started" in events:
                self.assertTrue(fetch_started.wait(3))
                second.set()
            events.append("started")
            return json.dumps(PAYLOAD).encode()

        q = iter([*jobs, None])

        def dispatch(op, **kw):
            if op == "claim":
                job = next(q)
                return {"job": job} if job else {"finished": True}
            if op == "describe":
                return {"account": ACCOUNT}
            if op == "precheck":
                return {"phase": "detail", "link": PAYLOAD}
            if op == "archive":
                return {"failures": 0, "quality": {"result": "stored"}}
            if op == "complete":
                self.assertFalse(kw["payload"]["errors"])
                events.append("done")
                return {"status": "succeeded"}
            return {}

        with (
            patch.object(host, "Store") as store,
            patch.object(host, "_event"),
            patch.object(host, "v1_python", return_value="stub"),
            patch.object(host, "_latest", side_effect=latest),
            patch.object(host, "reading_export", side_effect=fetch),
            patch.dict(os.environ, DP_WECHAT_LINK_WORKERS="2"),
        ):
            store.return_value.__enter__.return_value.call.side_effect = dispatch
            host.run([j["id"] for j in jobs])
        self.assertEqual(events, ["started", "started", "done", "done"])

    def test_no_rediscovery_or_refetch_on_later_retries(self):
        for phase, expected in [
            ("ingestion", ["precheck", "ingestion", "archive", "complete"]),
            ("archive", ["precheck", "archive", "complete"]),
        ]:
            recorded = []

            def send(op, **kw):
                recorded.append(op)
                if op == "complete":
                    return {"status": "succeeded"}
                return dict(phase=phase, quality={}, failures=0, status="succeeded")

            with (
                patch.object(host, "_event"),
                patch.object(host, "reading_export", side_effect=AssertionError),
            ):
                host.Attempt(
                    Obj(call=send), dict(id="a", source_id="b", attempt=2, phase=phase), 0
                ).consume({})
            self.assertEqual(recorded, expected)

    def test_verification_stops_detail_without_changing_full_mode(self):
        rpc = Mock()
        rpc.call.side_effect = [{"phase": "detail", "link": PAYLOAD}, {"status": "failed"}]
        response = Obj(stdout=json.dumps({"code": 302, "target": "/mp/wappoc_appmsgcaptcha"}))
        with (
            patch.object(host, "_event"),
            patch("scripts.wechat_reading_export.verify.shell_path", return_value="pwsh"),
            patch("scripts.wechat_reading_export.subprocess.run", return_value=response),
        ):
            self.assertEqual(host.reading_export(PAYLOAD)["readingError"], "redirect")
            host.Attempt(rpc, dict(id="a", source_id="b", attempt=1, phase="detail"), 0).consume({})
        self.assertEqual(
            rpc.call.call_args.kwargs["payload"]["errors"],
            [dict(stage="detail", reason="verification_required", retryable=False)],
        )

    def test_redirect_only_retries_detail(self):
        rpc = Mock()
        rpc.call.side_effect = [{"phase": "detail", "link": PAYLOAD}, {"status": "retrying"}]
        with (
            patch.object(host, "_event"),
            patch.object(host, "reading_export", return_value={"readingError": "redirect"}),
        ):
            host.Attempt(rpc, dict(id="a", source_id="b", attempt=1, phase="detail"), 0).consume({})
        self.assertEqual(
            rpc.call.call_args.kwargs["payload"]["errors"],
            [dict(stage="detail", reason="redirect", retryable=True)],
        )


@unittest.skipUnless(os.getenv("WEIXINMP_TEST_DATABASE") == "1", "isolated database only")
class StoreTest(unittest.TestCase):
    def fixture(self):
        from app.db import database

        source_id, user, org, account = (str(uuid4()) for _ in range(4))
        payload = {**PAYLOAD, "accountId": "gh_" + account}
        with database() as cur:
            cur.execute("INSERT INTO identity.users(id,name) VALUES(%s,'fixture')", (user,))
            cur.execute("INSERT INTO identity.organizations(id,name) VALUES(%s,%s)", (org, org))
            cur.execute(
                "INSERT INTO identity.memberships VALUES(%s,%s,'admin',%s)", (org, user, user)
            )
            cur.execute(
                """INSERT INTO data.source_accounts(id,platform,candidate_key,display_name,external_account_id)
                   VALUES(%s,'wechat',%s,%s,%s)""",
                (account, account, ACCOUNT, payload["accountId"]),
            )
            cur.execute(
                """INSERT INTO data.sources(id,org_id,account_id,scope,created_by)
                   VALUES(%s,%s,%s,'organization',%s)""",
                (source_id, org, account, user),
            )
            cur.execute(
                "INSERT INTO data.source_subscriptions(org_id,user_id,source_id) VALUES(%s,%s,%s)",
                (org, user, source_id),
            )
            cur.execute(
                "INSERT INTO data.collection_configs(source_id,provider_id) VALUES(%s,'manual-wechat')",
                (source_id,),
            )
            for kind in ("body", "raw", "image", "video"):
                cur.execute(
                    """INSERT INTO data.retention_policies(source_id,kind,storage_allowed,basis,changed_by)
                       VALUES(%s,%s,true,'fixture',%s)""",
                    (source_id, kind, user),
                )

            cur.execute(
                "INSERT INTO data.collector_platform_settings VALUES(%s,'wechat',true,'weixinmp_v2')",
                (org,),
            )
            cur.execute(
                "INSERT INTO data.collector_schedules VALUES(%s,true,600,now()-interval '1 minute')",
                (source_id,),
            )
        return source_id, payload

    def enqueue(self, sid):
        from app.db import database

        with database() as cur:
            cur.execute(
                """INSERT INTO data.collector_jobs(source_id,operation_id,trigger,collector_type)
                VALUES(%s,gen_random_uuid(),'manual','weixinmp_v1') RETURNING id""",
                (sid,),
            )
            return cur.fetchone()["id"]

    def test_scope_checked_before_any_dispatch(self):
        from app.db import database
        from scripts.wechat_link_store import dispatch

        sid, _ = self.fixture()
        key = self.enqueue(sid)
        with self.assertRaisesRegex(ValueError, "invalid_wechat_scope"):
            dispatch({"op": "claim", "ids": [key, str(uuid4())]})
        with database() as cur:
            cur.execute("SELECT status FROM data.collector_jobs WHERE id=%s", (key,))
            self.assertEqual(cur.fetchone()["status"], "queued")
            cur.execute(
                "UPDATE data.collector_platform_settings SET enabled=false WHERE org_id=(SELECT org_id FROM data.sources WHERE id=%s)",
                (sid,),
            )
        with self.assertRaisesRegex(ValueError, "wechat_scope_paused"):
            dispatch({"op": "claim", "ids": [key]})

    def test_terminal_error_discards_staged_text_but_retains_link(self):
        from app.collector_queue import Completion, complete
        from app.db import database
        from scripts import wechat_link_store as db

        sid, link = self.fixture()
        key = self.enqueue(sid)
        job = db.dispatch({"op": "claim", "ids": [key]})["job"]
        db.handoff(job, link)
        with database() as cur:
            db._checkpoint(cur, job, "ingestion", {"public_text": BODY})
        saved = complete(
            Completion(
                job_id=key,
                attempt=1,
                collector_type="weixinmp_v1",
                errors=[dict(stage="ingestion", reason="fixture_failure", retryable=False)],
            )
        )
        self.assertEqual(saved["status"], "failed")
        with database() as cur:
            cur.execute(
                "SELECT phase,link,pending FROM data.wechat_link_jobs WHERE job_id=%s", (key,)
            )
            state = cur.fetchone()
        self.assertEqual(state["phase"], "detail")
        self.assertEqual(state["link"]["url"], link["url"])
        self.assertIsNone(state["pending"])

    def test_scope_retry_dedup_archive(self):
        from app.db import database
        from scripts import wechat_link_store as db

        sid, link = self.fixture()
        b, other = self.fixture()
        one = self.enqueue(sid)
        two = self.enqueue(b)

        def claim(key):
            return db.dispatch({"op": "claim", "ids": [key]}).get("job")

        def finish(j, quality=None, stage="detail"):
            result = db.dispatch(
                dict(
                    op="complete",
                    payload=dict(
                        job_id=j["id"],
                        attempt=j["attempt"],
                        collector_type="weixinmp_v1",
                        quality=quality,
                        errors=[] if quality else [dict(stage=stage, reason="fixture_failure")],
                    ),
                )
            )
            if not quality:
                self.assertEqual(result["status"], "retrying")
                with database() as cur:
                    cur.execute(
                        "UPDATE data.collector_jobs SET ready_at=now() WHERE id=%s", (j["id"],)
                    )
            return result

        def page(data):
            return f"""<h1 id="activity-name">演示文章</h1>
                var msg_link = "{data["url"]}";
                var user_name = "{data["accountId"]}";
                var ct = "1796801700";
                <a id="js_name">{ACCOUNT}</a>
                <div id="js_content"><p>{BODY}</p></div>"""

        with patch.dict(os.environ, PGOPTIONS="-c role=dp_app"):
            j = claim(one)
            self.assertEqual(j["phase"], "discovery")
            self.assertIsNone(claim(two))
            db.handoff(j, {**link, "text": "untrusted", "readingPage": "not allowed"})
            self.assertNotIn("readingPage", db.precheck(j)["link"])
            t = claim(two)
            self.assertEqual(t["phase"], "discovery")
            db.handoff(t, other)
            finish(j)
            j = claim(one)
            self.assertEqual(j["phase"], "detail")
            with self.assertRaisesRegex(ValueError, "article_title_mismatch"):
                db.parse_page(j, page(link).replace("演示文章", "different"))
            db.parse_page(j, page(link))
            finish(j, stage="ingestion")
            j = claim(one)
            self.assertEqual(j["phase"], "ingestion")
            db.ingest(j)
            with database() as cur:
                cur.execute(
                    """SELECT r.status FROM data.collection_runs r JOIN data.collection_configs c
                           ON c.id=r.config_id WHERE c.source_id=%s""",
                    (sid,),
                )
                self.assertEqual(cur.fetchone()["status"], "running")
            with patch(
                "scripts.wechat_link_store.archive_objects",
                side_effect=lambda jobs, ready: [{"object_id": jobs[0].object_id}],
            ):
                self.assertEqual(db.archive(j)["failures"], 1)
            finish(j, stage="archive")
            j = claim(one)
            self.assertEqual(j["phase"], "archive")
            with patch("scripts.wechat_link_store.stage_history", side_effect=AssertionError):
                quality = db.archive(j)["quality"]
            self.assertEqual(quality["result"], "stored")
            receipt = finish(j, quality)
            self.assertEqual(receipt["status"], "succeeded")
            self.assertEqual(finish(j, quality), receipt)
            for addr in (link["url"], LONG, LONG):
                nxt = claim(self.enqueue(sid))
                alt = {**link, "url": addr}
                db.handoff(nxt, alt)
                state = db.precheck(nxt)
                if state["phase"] == "detail":
                    db.parse_page(nxt, page(alt))
                    db.ingest(nxt)
                    state = db.archive(nxt)
                self.assertEqual(state["quality"]["result"], "unchanged")
                self.assertEqual(finish(nxt, state["quality"])["content_id"], receipt["content_id"])
            with database() as cur:
                cur.execute("SELECT count(*) n FROM data.contents WHERE source_id=%s", (sid,))
                self.assertEqual(cur.fetchone()["n"], 1)
                cur.execute(
                    "SELECT count(*) n FROM data.collector_jobs WHERE source_id=%s AND trigger='scheduled'",
                    (sid,),
                )
                self.assertEqual(cur.fetchone()["n"], 0)
                cur.execute("SELECT pending FROM data.wechat_link_jobs WHERE job_id=%s", (one,))
                self.assertIsNone(cur.fetchone()["pending"])
            db.parse_page(t, page(other))
            db.ingest(t)
            other_id = finish(t, db.archive(t)["quality"])["content_id"]
            self.assertNotEqual(receipt["content_id"], other_id)
            with database() as cur:
                cur.execute(
                    """SELECT r.status FROM data.collection_runs r JOIN data.collection_configs c
                           ON c.id=r.config_id WHERE c.source_id=%s""",
                    (sid,),
                )
                self.assertEqual(cur.fetchone()["status"], "succeeded")
                cur.execute(
                    "UPDATE data.contents SET published_at=now() WHERE source_id=%s", (sid,)
                )
            stale = claim(self.enqueue(sid))
            db.handoff(stale, {**link, "publishedAt": "2020-01-01"})
            with self.assertRaisesRegex(ValueError, "weixinmp_latest_unconfirmed"):
                db.precheck(stale)
