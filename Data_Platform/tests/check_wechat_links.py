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

    def test_chinese_weekdays_take_precedence_over_older_numeric_cards(self):
        today = datetime(2026, 12, 14).date()
        parse = fast.RenderedReader._card_day
        self.assertEqual(parse("星期四", today).isoformat(), "2026-12-10")
        self.assertEqual(parse("星期二", today).isoformat(), "2026-12-08")
        self.assertEqual(parse("星期天", today).isoformat(), "2026-12-13")
        self.assertEqual(parse("周日 09:35", today).isoformat(), "2026-12-13")
        self.assertIsNone(parse("星期四盘面", today))
        self.assertEqual(parse("星期三", datetime(2026, 1, 1).date()).isoformat(), "2025-12-31")
        reader = fast.RenderedReader.__new__(fast.RenderedReader)
        reader._card_day = lambda label: parse(label, today)
        reader.types = Obj(Text="text", Button="button")
        reader.element = Obj(ControlTypeProperty=1)
        reader.ui = Obj(OrCondition=lambda *args: None)
        reader.condition = lambda x: x
        reader._rows = lambda *args: [
            Obj(Cached=Obj(Name=label, ControlType=kind, IsEnabled=True))
            for kind, label in [
                ("text", "置顶"),
                ("button", "置顶旧稿"),
                ("text", "星期四"),
                ("button", "新稿"),
                ("text", "星期二"),
                ("button", "前期"),
                ("text", "2026年12月7日"),
                ("button", "旧稿"),
            ]
        ]
        item, day = reader.newest_card(None)
        self.assertEqual((item.Cached.Name, day.isoformat()), ("新稿", "2026-12-10"))

    def test_search_distinguishes_stale_list_from_real_miss_and_delayed_hit(self):
        reader = fast.RenderedReader.__new__(fast.RenderedReader)
        previous = [(1, "旧账号 账号描述：示例")]

        def first(query):
            reader._before = reader._names(previous)
            return 1, previous

        reader.root = Mock(return_value=1)
        reader.types = Obj(Text="text")
        reader.elements = Mock(return_value=[])
        reader.find_page = lambda root, prefix, **kw: 1 if kw["type"] == "51" else None
        reader.wait = lambda probe, **kw: probe()
        with patch.object(fast.LinkReader, "_search_cards", side_effect=first):
            reader.account_cards = Mock(return_value=[(2, "旧账号 账号描述：动态变化")])
            with self.assertRaisesRegex(RuntimeError, "weixinmp_search_stale"):
                reader._search_cards(ACCOUNT)
            reader.account_cards = Mock(return_value=[(2, "新候选 账号描述：示例")])
            with self.assertRaisesRegex(RuntimeError, "weixinmp_no_exact_account"):
                reader._search_cards(ACCOUNT)
            reader.account_cards = Mock(return_value=[(3, ACCOUNT + " 账号描述：示例")])
            self.assertEqual(reader._search_cards(ACCOUNT)[1][0][0], 3)
            reader.account_cards = Mock(
                side_effect=[previous, [(4, ACCOUNT + " 账号描述：延迟刷新")]]
            )
            self.assertEqual(reader._search_cards(ACCOUNT)[1][0][0], 4)
            self.assertEqual(reader.account_cards.call_count, 2)

    def test_rendered_handoff_before_close(self):
        reader = fast.RenderedReader.__new__(fast.RenderedReader)
        reader.wait = lambda read, **kw: read()
        reader.browser_pages = lambda prefix: iter([(1, "other"), (2, "current")])
        reader.value = lambda doc: PAYLOAD["url"] if doc == "current" else LONG
        reader.element = Obj(AutomationIdProperty="id")
        reader.find = lambda doc, kind, key, **kw: Obj(
            Current=Obj(Name={"js_name": ACCOUNT, "activity-name": PAYLOAD["title"]}[key])
        )
        steps = []
        reader.close_tabs = lambda tabs: steps.append("close")
        reader.article_publication = lambda doc, **kw: "2026年12月9日 13:35"

        def body(doc):
            self.assertEqual(doc, "current")
            steps.append("body")
            return BODY

        reader.article_text = body
        with patch.object(fast.LinkReader, "read_latest", return_value=PAYLOAD):
            data = reader.latest(ACCOUNT, "")
            self.assertEqual(steps, ["body", "close"])
            self.assertEqual(data["rendered"], dict(text=BODY, publishedAt="2026年12月9日 13:35"))
            reader.find = lambda doc, kind, key, **kw: Obj(Current=Obj(Name=PAYLOAD["title"]))
            with self.assertRaisesRegex(RuntimeError, "article_publisher_mismatch"):
                reader.latest(ACCOUNT, "")
            self.assertEqual(steps, ["body", "close", "close"])

    def test_background_fallback_requires_verified_text_and_exhausted_transport(self):
        for error, has_text, last, retain in [
            ("request_failed", True, False, False),
            ("request_failed", True, True, True),
            ("verification_required", True, False, True),
            ("verification_required", False, True, False),
            ("article_title_mismatch", True, True, False),
        ]:
            calls = []

            def send(op, **kw):
                calls.append(op)
                if op == "precheck":
                    return dict(phase="detail", link=PAYLOAD, has_text=has_text, last_attempt=last)
                if op == "complete":
                    self.assertEqual(bool(kw["payload"]["errors"]), not retain)
                    return dict(status="succeeded" if retain else "failed")
                return dict(quality={}, failures=0)

            with (
                self.subTest(error=error, last=last, has_text=has_text),
                patch.object(host, "_event"),
                patch.object(host, "reading_export", return_value={"readingError": error}),
            ):
                host.Attempt(
                    Obj(call=send), dict(id="j", source_id="s", attempt=1, phase="detail"), 0
                ).consume({})
                self.assertEqual(
                    calls,
                    [
                        "precheck",
                        *(["retain_text", "ingestion", "archive"] if retain else []),
                        "complete",
                    ],
                )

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

    def test_retitle_blocks_insert_without_guessing_an_alias(self):
        from scripts.wechat_identity import resolve

        published = datetime.fromisoformat("2026-12-09T09:00:00+08:00")
        body = "".join(f"第{i}期公开数据" for i in range(130))
        original = dict(
            id="known",
            source_id="a",
            external_content_id="short",
            status="active",
            title="修改前",
            published_at=published,
            body_text=body,
            visible=True,
            body_erased_at=None,
            mapped=False,
            layout=False,
        )
        cur = Mock()
        cur.fetchall.return_value = [original]
        changed = dict(
            article_url=LONG,
            article_id="ABC:32:1",
            published_at=published.isoformat(),
            published_precision="minute",
            title="修改后",
            public_text=body.replace("第32期", "第32期修订"),
        )
        self.assertIsNone(resolve(cur, "a", changed, verified=True))
        with self.assertRaisesRegex(ValueError, "ambiguous_article_identity"):
            resolve(cur, "a", changed, verified=True, reject_collision=True)
        for different in [
            dict(public_text="另一篇的正文" * 240),
            dict(published_at="2026-12-09T09:01:00+08:00"),
        ]:
            self.assertIsNone(
                resolve(cur, "a", {**changed, **different}, verified=True, reject_collision=True)
            )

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
            self.assertTrue(kwargs["rendered"] and kwargs["no_mouse"])
            self.assertFalse(kwargs["link_only"])
            if "started" in events:
                self.assertTrue(fetch_started.wait(3))
                second.set()
            events.append("started")
            return json.dumps(
                dict(PAYLOAD, rendered={"text": BODY, "publishedAt": "2026年12月9日 13:35"})
            ).encode()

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
            patch.dict(os.environ, DP_WECHAT_LINK_WORKERS="2", DP_WECHAT_LINK_ONLY="0"),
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

    def test_manual_retry_discovery_delay_is_relative_to_new_budget(self):
        from app.db import database
        from scripts import wechat_link_store as db

        sid, _ = self.fixture()
        key = self.enqueue(sid)
        with database() as cur:
            cur.execute(
                "UPDATE data.collector_jobs SET attempts=3,attempt_limit=6 WHERE id=%s", (key,)
            )
        for attempt, delay in [(4, 5), (5, 10), (6, None)]:
            job = db.dispatch({"op": "claim", "ids": [key]})["job"]
            self.assertEqual(job["attempt"], attempt)
            receipt = db.dispatch(
                dict(
                    op="complete",
                    payload=dict(
                        job_id=key,
                        attempt=attempt,
                        collector_type="weixinmp_v1",
                        errors=[dict(stage="discovery", reason="weixinmp_search_stale")],
                    ),
                )
            )
            self.assertEqual(receipt["status"], "retrying" if delay else "failed")
            with database() as cur:
                cur.execute(
                    "SELECT extract(epoch FROM retry_at-finished_at) AS wait FROM data.collector_attempts WHERE job_id=%s AND attempt=%s",
                    (key, attempt),
                )
                self.assertEqual(cur.fetchone()["wait"], delay)
                if delay:
                    cur.execute("UPDATE data.collector_jobs SET ready_at=now() WHERE id=%s", (key,))

    def test_desktop_checkpoint_retry_and_dedup(self):
        from app.db import database
        from scripts import wechat_link_store as db

        sid, link = self.fixture()
        key = self.enqueue(sid)
        link["rendered"] = dict(text=BODY, publishedAt="2026年12月9日 13:35")

        def claim():
            return db.dispatch({"op": "claim", "ids": [key]})["job"]

        def finish(job, **kwargs):
            return db.dispatch(
                dict(
                    op="complete",
                    payload=dict(
                        job_id=key, attempt=job["attempt"], collector_type="weixinmp_v1", **kwargs
                    ),
                )
            )

        with patch.dict(os.environ, PGOPTIONS="-c role=dp_app"):
            job = claim()
            for bad in ("2026年12月9日", "2026年12月8日 13:35"):
                with self.assertRaisesRegex(ValueError, "article_publication_mismatch"):
                    db.handoff(job, dict(link, rendered=dict(text=BODY, publishedAt=bad)))
            db.handoff(job, link)
            db.handoff(job, link)
            self.assertNotIn(BODY, json.dumps(db.precheck(job), ensure_ascii=False))
            with self.assertRaisesRegex(ValueError, "invalid_handoff_phase"):
                db.retain_text(job, "article_publisher_mismatch")
            for attempt in (1, 2):
                self.assertFalse(db.precheck(job)["last_attempt"])
                with self.assertRaisesRegex(ValueError, "invalid_handoff_phase"):
                    db.retain_text(job, "request_failed")
                self.assertEqual(
                    finish(job, errors=[dict(stage="detail", reason="request_failed")])["status"],
                    "retrying",
                )
                with database() as cur:
                    cur.execute("UPDATE data.collector_jobs SET ready_at=now() WHERE id=%s", (key,))
                job = claim()
                self.assertEqual(job["phase"], "detail")
            self.assertTrue(db.precheck(job)["last_attempt"])
            db.retain_text(job, "request_failed")
            db.ingest(job)
            quality = db.archive(job)["quality"]
            self.assertEqual(quality["media_status"], "detail_unavailable")
            self.assertEqual(quality["detail_error"], "request_failed")
            self.assertEqual(quality["body_chars"], len(BODY))
            self.assertEqual(quality["export_body_chars"], len(BODY))
            self.assertEqual(db.precheck(job)["quality"], quality)
            cid = finish(job, quality=quality)["content_id"]
            with database() as cur:
                cur.execute(
                    "SELECT link,pending FROM data.wechat_link_jobs WHERE job_id=%s", (key,)
                )
                self.assertNotIn(BODY, str(cur.fetchone()))
            key = self.enqueue(sid)
            job = claim()
            db.handoff(job, dict(link, url=LONG))
            db.retain_text(job, "verification_required")
            db.ingest(job)
            quality = db.archive(job)["quality"]
            self.assertEqual(quality["result"], "unchanged")
            self.assertEqual(finish(job, quality=quality)["content_id"], cid)
            with database() as cur:
                cur.execute(
                    "SELECT version,body_text FROM data.contents WHERE source_id=%s", (sid,)
                )
                self.assertEqual(cur.fetchall(), [dict(version=1, body_text=BODY)])
            key = self.enqueue(sid)
            job = claim()
            collision = dict(
                link,
                url=LONG.replace("mid=32", "mid=33"),
                rendered={**link["rendered"], "text": BODY + "不同"},
            )
            db.handoff(job, collision)
            db.retain_text(job, "verification_required")
            with self.assertRaisesRegex(ValueError, "ambiguous_article_identity"):
                db.ingest(job)
            finish(
                job,
                errors=[
                    dict(stage="ingestion", reason="ambiguous_article_identity", retryable=False)
                ],
            )

            key = self.enqueue(sid)
            job = claim()
            earlier = dict(link, rendered=dict(text=BODY, publishedAt="2026年12月9日 13:34"))
            db.handoff(job, earlier)
            with self.assertRaisesRegex(ValueError, "weixinmp_latest_unconfirmed"):
                db.precheck(job)
            finish(
                job,
                errors=[
                    dict(stage="detail", reason="weixinmp_latest_unconfirmed", retryable=False)
                ],
            )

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
            db.handoff(t, dict(other, rendered=dict(text=BODY, publishedAt="2026年12月9日 15:35")))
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
            with self.assertRaisesRegex(ValueError, "article_publication_mismatch"):
                db.parse_page(t, page(other).replace("1796801700", "1796801760"))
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
