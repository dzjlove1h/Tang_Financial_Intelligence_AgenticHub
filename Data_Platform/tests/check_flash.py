"""Isolated HTTP + PostgreSQL + headless Chromium checks. See scripts/check-flash.ps1."""

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import psycopg2
from psycopg2.extras import RealDictCursor

from app.flash.adapters import Reader, SourceError
from app.flash.eqn import Page, parse_page
from app.flash.models import SHANGHAI, Entry, Options, normalize, utc
from app.flash.reading import FlashReading
from app.flash.storage import expire, persist
from app.flash.worker import Worker

ROOT = "/v1/flash-news"


def _card(platform, stamp, body, number, hot=False):
    if platform == "cls":
        return f"""<div class="p-t-20 p-b-20"><div class="c-b m-b-15 o-h f-s-16 w-b-a">
            <span class="{"c-de0422" if hot else ""}">{stamp} {body}</span></div>
            <a href="https://www.cls.cn/detail/{number}?token=ignored">详情</a></div>"""
    return f"""<div class="jin-flash-item-container is-normal"><div class="jin-flash-item flash {"is-important" if hot else ""}">
        <span class="item-time">{stamp}</span><div class="right-content"><div class="flash-text">{body}</div></div>
        <a href="https://flash.jin10.com/detail/{number}.html?test=ignored">详情</a></div></div>"""


class Local(BaseHTTPRequestHandler):
    hits = 0
    markup = ""

    def log_message(self, *args):
        pass

    def do_GET(self):
        status = 200
        if self.path == "/robots.txt":
            text = "User-agent: *\nDisallow: /forbidden\n"
        elif self.path in ("/403", "/429"):
            text = "stop"
            status = int(self.path[1:])
        elif self.path == "/challenge":
            text = "请完成安全验证"
        else:
            Local.hits += 1
            text = Local.markup
        data = (
            '<meta charset="utf-8"><link rel="icon" href="data:,">' + text
            if self.path != "/robots.txt"
            else text
        ).encode()
        self.send_response(status)
        self.send_header(
            "Content-Type",
            "text/plain" if self.path == "/robots.txt" else "text/html; charset=utf-8",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _wait(read, expect, timeout=45):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        value = read()
        if expect(value):
            return value
        time.sleep(0.15)
    if isinstance(value, dict):
        value = {
            k: value.get(k)
            for k in ("state", "health", "last_error", "next_retry_at", "heartbeat_at")
        }
    raise AssertionError("timeout: " + str(value)[:480])


class FlashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if (
            not os.getenv("COMPOSE_PROJECT_NAME", "").startswith("tang-acceptance-flash015-fixture")
            or os.getenv("PGHOST") != "127.0.0.1"
            or not os.getenv("TEST_BASE_URL", "").startswith("http://127.0.0.1:")
        ):
            raise RuntimeError("Use a dedicated fixture Compose project")
        cls.org = os.environ["DP_FLASH_ORG_ID"]
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Local)
        cls.local = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def api(self, path, method="GET", data=None, status=200, token="FLASH_TEST_TOKEN"):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + os.environ[token]
        request = Request(
            os.environ["TEST_BASE_URL"] + path,
            data=json.dumps(data).encode() if data is not None else None,
            method=method,
            headers=headers,
        )
        try:
            answer = urlopen(request, timeout=12)
        except HTTPError as error:
            answer = error
        with answer:
            body = json.load(answer)
            self.assertEqual(answer.code, status, (path, body))
            if status >= 400:
                self.assertTrue({"code", "detail", "request_id"} <= body.keys())
            return body

    def settings(self, platform="cls", data=None, **kwargs):
        return self.api(
            f"/v1/collectors/{platform}/settings", "PUT" if data else "GET", data, **kwargs
        )

    def command(self, action, platform="cls", expected=202, **params):
        return self.api(
            f"/v1/collectors/{platform}/commands", "POST", dict(action=action, **params), expected
        )

    def listen(self, cursor, count=1, last=None, query=""):
        headers = {"Authorization": "Bearer " + os.environ["FLASH_MEMBER"]}
        if last is not None:
            headers["Last-Event-ID"] = str(last)
        path = os.environ["TEST_BASE_URL"] + ROOT + f"/stream?after={cursor}" + query
        received = []
        with urlopen(Request(path, headers=headers), timeout=12) as reply:
            self.assertEqual(reply.headers.get("X-Accel-Buffering"), "no")
            for line in reply:
                if line.startswith(b"data: "):
                    received.append(json.loads(line[6:]))
                    if len(received) == count:
                        return received
                if line.startswith(b": heartbeat"):
                    break
        self.fail("event missing")

    def new_run(self, conn, platform):
        with conn, conn.cursor() as db:
            db.execute(
                """INSERT INTO data.flash_runs(org_id,platform,trigger,status,started_at)
                     VALUES (%s,%s,'sync','running',now()) RETURNING id""",
                (self.org, platform),
            )
            return db.fetchone()["id"]

    def test_contract_and_isolation(self):
        self.api(ROOT, status=401, token=None)
        schema = self.api("/openapi.json", token=None)
        self.assertIn(
            "text/event-stream",
            schema["paths"][ROOT + "/stream"]["get"]["responses"]["200"]["content"],
        )
        for bad in (
            "?platform=x",
            "?limit=0",
            "?start_time=2020-02-02",
            "/changes?after=-1",
            "/stream?after=999999999",
        ):
            self.api(ROOT + bad, status=422)
        for who in ("FLASH_OTHER", "FLASH_MEMBER"):
            self.settings(data={"enabled": True}, token=who, status=403)
        for opts in ({"poll_ms": 1}, {"cookie": "secret"}, {"mode": "article"}):
            self.settings(data={"enabled": True, "options": opts}, status=422)
        self.settings("x", {"enabled": True, "options": {}}, status=422)
        self.settings("cls", {"enabled": True, "collector_type": "weixinmp_v1"}, status=422)
        for platform in ("wechat", "x", "xiaohongshu", "douyin", "cls", "jin10", "eqn"):
            self.assertEqual(self.settings(platform)["platform"], platform)
        self.assertEqual(len(self.api("/v1/monitoring")["flash"]), 3)
        self.api("/v1/collection-jobs?platform=jin10&source_id=" + str(uuid4()), status=422)
        self.assertEqual(self.api(ROOT, token="FLASH_OTHER")["items"], [])

    def test_eqn_rest_and_feed_isolation(self):
        for platform, wrong in (
            ("eqn", {"poll_ms": 100}),
            ("eqn", {"mode": "public_dom"}),
            ("eqn", {"poll_seconds": 4}),
            ("eqn", {"poll_seconds": 61}),
            ("jin10", {"poll_seconds": 10}),
            ("cls", {"mode": "public_rest"}),
        ):
            self.settings(platform, {"enabled": True, "options": wrong}, status=422)
        self.settings("eqn", {"enabled": True}, token="FLASH_MEMBER", status=403)
        source = self.settings(
            "eqn", {"enabled": True, "options": {"poll_seconds": 5, "mode": "public_rest"}}
        )
        self.assertNotIn("poll_ms", source["options"])
        self.assertEqual(source["options"]["mode"], "public_rest")
        for filters in (
            {"category": "OI异动"},
            {"platform": "eqn", "category": "美股"},
            {"platform": "eqn", "important_only": "true"},
        ):
            for path in ("?", "/changes?after=0&", "/stream?after=0&"):
                self.api(ROOT + path + urlencode(filters), status=422)
        cursor = self.api(ROOT)["event_cursor"]
        stamp = utc() - timedelta(minutes=5)
        numbers = {"pricechange": 71001, "oi": 71002, "major": 71003}

        def fake(request, timeout):
            if request.etag:
                return Page(utc(), 304, [], etag=request.etag)
            key = request.channel
            item = {
                "no": numbers[key],
                "time": stamp.isoformat(),
                "zh": "rest-test-" + key,
                "channels": [key],
                "url": f"https://eqn.news/monitor/{numbers[key]}",
            }
            past = dict(item, no=numbers[key] + 100, time=(stamp - timedelta(days=2)).isoformat())
            return parse_page({"items": [item, past]}, key, utc(), '"head"')

        with tempfile.TemporaryDirectory() as temp, patch("app.flash.eqn_feed.fetch", fake):
            worker = Worker(self.org, "eqn", Path(temp))
            loop = threading.Thread(target=worker.serve, daemon=True)
            loop.start()
            try:
                dedicated = ROOT + "?platform=eqn"
                rows = _wait(lambda: self.api(dedicated), lambda v: len(v["items"]) == 3, 15)[
                    "items"
                ]
                self.assertEqual({v["external_id"] for v in rows}, {"71001", "71002", "71003"})
                self.assertTrue(all(not v["important"] and not v["time_inferred"] for v in rows))
                self.assertFalse(self.api(ROOT + "?keyword=rest-test-")["items"])
                self.api(ROOT + "?cursor=" + rows[0]["id"], status=422)
                self.api(ROOT + "/" + rows[0]["id"], token="FLASH_OTHER", status=404)
                self.assertFalse(self.api(ROOT + f"/changes?after={cursor}")["items"])
                changes = self.api(ROOT + f"/changes?after={cursor}&platform=eqn")["items"]
                self.assertEqual(len(changes), 3)
                self.assertTrue(all(m["compensated"] for m in changes))
                self.assertEqual(self.listen(cursor, 3, query="&platform=eqn"), changes)
                oi = self.api(dedicated + "&" + urlencode({"category": "OI异动"}))["items"]
                self.assertEqual([v["external_id"] for v in oi], ["71002"])
                versions = self.api(ROOT + "/" + oi[0]["id"] + "/versions")["items"]
                self.assertIsNone(versions[0]["dom_seen_at"])
                stats = self.api(ROOT + "/stats?platform=eqn")["platforms"][0]
                self.assertEqual(stats["live_official_samples"], 0)
                self.assertIsNone(stats["avg_official_ms"])
                job = self.command("sync", "eqn", operation_id=str(uuid4()))

                def result():
                    page = self.api("/v1/collection-jobs?platform=eqn")
                    return next(v for v in page["items"] if v["id"] == job["id"])

                _wait(result, lambda v: v["status"] == "succeeded", 15)
                _wait(
                    lambda: self.settings("eqn"),
                    lambda v: v["checkpoint"]["channels"]["pricechange"].get("not_modified"),
                    12,
                )
                self.assertTrue(all(r["version"] == 1 for r in self.api(dedicated)["items"]))
                self.command("pause", "eqn")
                _wait(lambda: self.settings("eqn"), lambda v: v["state"] == "paused", 8)
                self.command("resume", "eqn")
                _wait(lambda: self.settings("eqn"), lambda v: v["health"] == "running", 8)
            finally:
                worker.stop.set()
                loop.join(10)
                self.assertFalse(loop.is_alive())

    def test_robots_and_visible_rows(self):
        for path, code in (
            ("/forbidden", "robots_restricted"),
            ("/403", "http_403"),
            ("/429", "http_429"),
            ("/challenge", "challenge"),
        ):
            reader = Reader("cls", Options())
            reader.target = self.local + path
            before = Local.hits
            try:
                with self.assertRaisesRegex(SourceError, code):
                    reader.open()
                    reader.read()
            finally:
                reader.close()
            if path == "/forbidden":
                self.assertEqual(before, Local.hits)
        for platform in ("cls", "jin10"):
            wrapper = "f-l w-894" if platform == "cls" else "jin-flash_list"
            Local.markup = (
                f'<main class="{wrapper}">'
                + _card(platform, "10:00:00", "可见", 1, True)
                + _card(platform, "10:00:00", "开通会员", 2)
                + _card(platform, "10:00", "分钟", 3)
                + "</main>"
            )
            reader = Reader(platform, Options())
            reader.target = self.local + "/public"
            try:
                reader.open()
                first = reader.read()
                self.assertEqual(len(first[0]["entries"]), 1)
                self.assertNotIn("?", first[0]["entries"][0]["link"])
                self.assertTrue(first[0]["entries"][0]["important_hint"])
                self.assertEqual(reader.read(), first)
                reader.ack(first[0]["seq"])
                newer = "".join(_card(platform, "10:00:01", str(i), i) for i in range(4, 28))
                newer += _card(platform, "09:59:59", "迟到", 28)
                reader.page.evaluate(
                    """html=>setTimeout(()=>document.querySelector('main')
                    .insertAdjacentHTML('afterbegin',html),100)""",
                    newer,
                )
                start = time.monotonic()
                added = reader.read(wait_ms=2000)
                self.assertLess(time.monotonic() - start, 1.8)
                self.assertEqual(len(added[0]["entries"]), 25)
                self.assertEqual(reader.read(wait_ms=2000), added)
                reader.ack(added[0]["seq"])
                self.assertFalse(reader.read(wait_ms=60))
                self.assertTrue(reader.read(snapshot=True, wait_ms=2000)[0]["baseline"])
                reader.page.evaluate(
                    "()=>document.querySelector('main').firstElementChild.remove()"
                )
                reader.page.wait_for_timeout(60)
                self.assertFalse(reader.read())
                reader.page.evaluate(
                    "()=>setTimeout(()=>document.body.append('请完成安全验证'),80)"
                )
                with self.assertRaisesRegex(SourceError, "challenge"):
                    reader.read(wait_ms=2000)
            finally:
                reader.close()

    def test_ingest_and_replay(self):
        start = self.api(ROOT)["event_cursor"]
        stamp = utc().astimezone(SHANGHAI).strftime("%H:%M:%S")
        prefix = str(uuid4().int)[:18]

        def row(n, body, hot=False):
            return {
                "body": body + prefix,
                "clock": stamp,
                "link": f"https://www.cls.cn/detail/{prefix}{n}",
                "important_hint": hot,
                "category": "测试",
            }

        def batch(*rows):
            return dict(
                entries=rows,
                seen_ms=int(time.time() * 1000),
                received_at=utc().isoformat(),
                baseline=False,
                batch_id=str(uuid4()),
            )

        self.settings("cls", {"enabled": True})
        self.settings("jin10", {"enabled": True})
        with closing(psycopg2.connect(cursor_factory=RealDictCursor)) as conn:
            run = self.new_run(conn, "cls")

            def save(data):
                return persist(conn, self.org, "cls", run, data, Options())

            bad = dict(row(6, "invalid"), clock="24:00:00")
            data = batch(
                row(1, "first", True),
                row(2, "second"),
                bad,
                row(1, "first", True),
                dict(row(3, "late"), clock="00:00:01"),
            )
            previous = self.settings().get("checkpoint")
            with self.assertRaises(psycopg2.errors.ForeignKeyViolation):
                persist(conn, self.org, "cls", str(uuid4()), data, Options())
            self.assertEqual(self.settings().get("checkpoint"), previous)
            self.assertFalse(self.api(ROOT + "/changes?after=" + str(start))["items"])
            with ThreadPoolExecutor(2) as pool:
                subscribers = [pool.submit(self.listen, start, 3) for _ in range(2)]
                outcome = save(data)
                self.assertEqual(
                    (outcome["inserted"], outcome["duplicates"], outcome["rejected"]), (3, 1, 1)
                )
                events = subscribers[0].result(timeout=14)
                self.assertEqual(events, subscribers[1].result(timeout=14))
            self.assertEqual(save(data)["duplicates"], 0)
            self.assertEqual(save(batch(row(1, "first", True)))["duplicates"], 1)
            key = events[0]["id"]
            self.assertEqual(self.api(ROOT + "/" + key)["version"], 1)
            self.api(ROOT + "/" + key, status=404, token="FLASH_OTHER")
            self.api(ROOT + "/" + key + "/versions", status=404, token="FLASH_OTHER")
            cursor = events[-1]["event_id"]
            filters = "?" + urlencode(
                {"platform": "cls", "keyword": prefix, "category": "测试", "limit": 1}
            )
            found = set()
            page = self.api(ROOT + filters)
            while page["items"]:
                found.add(page["items"][0]["id"])
                if not page["next_cursor"]:
                    break
                page = self.api(ROOT + filters + "&cursor=" + page["next_cursor"])
            self.assertEqual(len(found), 3)
            selected = self.api(ROOT + filters + "&important_only=true")["items"]
            self.assertEqual(len(selected), 1)
            streamed = FlashReading.from_news(events[0]["item"])
            self.assertEqual(FlashReading.from_news(selected[0]), streamed)
            self.assertIs(streamed.important, True)
            save(batch(row(1, "revision")))
            demoted = self.listen(start, last=cursor, query="&important_only=true")[0]
            self.assertEqual(demoted["type"], "removed")
            self.assertIsNone(demoted["item"])
            save(batch(dict(row(1, "withdrawn"), status="withdrawn")))
            replay = self.api(ROOT + f"/changes?after={cursor}&limit=1")
            self.assertTrue(replay["has_more"])
            self.assertEqual(replay["items"][0]["item"]["version"], 2)
            self.assertEqual(self.listen(0, last=replay["cursor"])[0]["type"], "withdrawn")
            self.assertEqual(self.api(ROOT + "/" + key)["status"], "withdrawn")
            revs = self.api(ROOT + "/" + key + "/versions")
            self.assertEqual([v["snapshot"]["version"] for v in revs["items"]], [3, 2, 1])
            history = [FlashReading.from_news(v["snapshot"]) for v in revs["items"]]
            self.assertEqual(
                history, [None, FlashReading.from_news(replay["items"][0]["item"]), streamed]
            )
            self.assertIs(history[1].important, False)
            self.assertIsNone(revs["items"][0]["source_ms"])
            self.assertIsNotNone(revs["items"][0]["write_ms"])
            self.assertFalse(self.api("/v1/contents?platform=cls")["items"])
            other = self.new_run(conn, "jin10")
            item = dict(
                row(1, "first", True), link=f"https://flash.jin10.com/detail/{prefix}1.html"
            )
            persist(conn, self.org, "jin10", other, batch(item), Options())
            latest = self.api(ROOT + "?keyword=first" + prefix)["items"]
            changes = self.api(ROOT + f"/changes?after={cursor}&platform=jin10")["items"]
            self.assertEqual((len(latest), len(changes)), (1, 1))
            reading = FlashReading.from_news(latest[0])
            self.assertEqual(reading, FlashReading.from_news(changes[0]["item"]))
            self.assertEqual((reading.platform, reading.link), ("jin10", item["link"]))
            stats = self.api(ROOT + "/stats?platform=cls")["platforms"][0]
            self.assertGreaterEqual(stats["added"], 3)
            self.assertGreaterEqual(stats["duplicates"], 2)
            self.assertIsNotNone(stats["p95_ms"])
            self.assertIsNotNone(stats["p95_capture_ms"])
            self.assertIsNotNone(stats["p95_dom_ingest_ms"])
            self.assertGreaterEqual(stats["dom_delay_alerts"], 0)
            self.assertGreaterEqual(stats["failures"], 1)
            with conn, conn.cursor() as db:
                db.execute(
                    "UPDATE data.flash_news SET updated_at=now()-interval '10 days' WHERE id=%s",
                    (key,),
                )
                expire(db, self.org, "cls", Options(retention_days=8))
            self.api(ROOT + f"/changes?after={cursor}", status=410)
            self.api(ROOT + f"/stream?after={cursor}", status=410)
            self.api(ROOT + "/" + key, status=404)
            self.api(ROOT + "/changes?after=" + str(self.api(ROOT)["event_cursor"]))

    def test_jin10_permalink_preserves_history(self):
        self.settings("jin10", {"enabled": True})
        label = uuid4().hex
        link = f"https://flash.jin10.com/detail/{str(uuid4().int)[:20]}"
        stamp = utc() - timedelta(seconds=1)
        base = dict(clock="13:09:49", title=label, important_hint=False, link=link)
        first = dict(base, body="初稿")
        edit = dict(base, body="更新后的正文")
        marked = dict(edit, important_hint=True)
        with closing(psycopg2.connect(cursor_factory=RealDictCursor)) as conn:
            run = self.new_run(conn, "jin10")
            for i, row in enumerate([first, edit, marked, marked]):
                batch = dict(
                    entries=[row],
                    seen_ms=int(stamp.timestamp() * 1000) + i,
                    received_at=utc().isoformat(),
                    baseline=False,
                    batch_id=str(uuid4()),
                )
                result = persist(conn, self.org, "jin10", run, batch, Options())
                self.assertEqual(result["rejected"], 0)
            self.assertEqual(result["duplicates"], 1)

        path = ROOT + "?platform=jin10&keyword=" + label
        current = self.api(path)["items"]
        self.assertEqual(len(current), 1)
        self.assertEqual(self.api(path + "&important_only=true")["items"], current)
        self.assertEqual(current[0]["link"], link)
        versions = self.api(ROOT + "/" + current[0]["id"] + "/versions")["items"]
        self.assertEqual(
            [
                (v["event_type"], v["snapshot"]["version"], v["snapshot"]["important"])
                for v in versions
            ],
            [("updated", 3, True), ("updated", 2, False), ("created", 1, False)],
        )

    def test_midnight(self):
        item = Entry(clock="23:59:59", body="midnight", important_hint=False)
        result = normalize("jin10", item, datetime(2026, 12, 13, 16, 0, 1, tzinfo=UTC))
        self.assertTrue(result["published_at"].startswith("2026-12-13T15:59:59"))
        self.assertIsNone(result["official_published_at"])

    def test_native_category_routes_and_events(self):
        self.settings("jin10", {"enabled": True})
        name = "route-" + uuid4().hex
        news = dict(clock="00:03:05", body=name, important_hint=True)
        card = dict(news, card_id=str(uuid4().int)[:20])
        labeled = dict(
            card, native_categories=[{"name": "公司"}, {"name": "美股"}, {"name": "科技"}]
        )
        url = ROOT + "?" + urlencode({"platform": "jin10", "keyword": name})
        market = urlencode({"category": "美股", "platform": "jin10", "important_only": "true"})
        stamp = int(time.time() * 1000)
        with closing(psycopg2.connect(cursor_factory=RealDictCursor)) as conn:
            run = self.new_run(conn, "jin10")

            def write(row, only=False, baseline=False):
                nonlocal stamp
                stamp += 1
                return persist(
                    conn,
                    self.org,
                    "jin10",
                    run,
                    dict(
                        entries=[row],
                        received_at=utc().isoformat(),
                        seen_ms=stamp,
                        baseline=baseline,
                        native_only=only,
                    ),
                    Options(),
                )

            self.assertEqual(write(labeled, True)["inserted"], 0)
            self.assertFalse(self.api(url)["items"])
            self.assertEqual(write(news)["inserted"], 1)
            old = self.api(url)["items"][0]
            self.assertEqual(write(card, baseline=True)["updated"], 1)
            plain = self.api(url)
            self.assertEqual([r["id"] for r in plain["items"]], [old["id"]])
            self.assertEqual(plain["items"][0]["external_id"], card["card_id"])
            self.assertIsNone(plain["items"][0]["link"])
            cursor = plain["event_cursor"]
            before = self.settings("jin10")["checkpoint"]
            self.assertEqual(write(labeled, True)["updated"], 1)
            self.assertEqual(self.settings("jin10")["checkpoint"], before)
            self.assertEqual(write(card)["duplicates"], 1)
            self.assertEqual(write(labeled, True)["duplicates"], 1)
            current = self.api(url)["items"][0]
            self.assertEqual(current["categories"], ["美股", "行业公司"])
            self.assertEqual(current["category"], "美股")
            self.assertEqual(len(current["native_categories"]), 3)
            self.assertEqual(
                self.api(url + "&" + urlencode({"category": "行业公司"}))["items"], [current]
            )
            self.assertFalse(self.api(url + "&" + urlencode({"category": "A股"}))["items"])
            path = ROOT + "/changes?after=" + str(cursor) + "&" + market
            self.api(path, token="FLASH_OTHER", status=422)
            self.assertFalse(
                self.api(ROOT + "/changes?after=0&" + market, token="FLASH_OTHER")["items"]
            )
            actual = self.api(path)
            self.assertEqual(actual["items"][0]["item"], current)
            self.assertEqual(self.listen(cursor, query="&" + market), actual["items"])
            self.assertEqual(write(dict(card, body=name + " edit"))["updated"], 1)
            self.assertEqual(write(labeled, True)["duplicates"], 1)
            self.assertEqual(write(card, baseline=True)["duplicates"], 1)
            removed = self.api(path)["items"][-1]
            self.assertEqual(
                (removed["id"], removed["type"], removed["item"]), (old["id"], "removed", None)
            )
            self.assertEqual(self.api(url)["items"][0]["categories"], [])
            self.assertEqual(self.api(url)["items"][0]["version"], 4)
            self.assertEqual(
                write(
                    dict(
                        card,
                        body=name + " edit",
                        important_hint=False,
                        native_categories=[{"name": "美股"}],
                    )
                )["updated"],
                1,
            )
            self.assertEqual(len(self.api(path)["items"]), 2)
            history = self.api(ROOT + "/" + old["id"] + "/versions")["items"]
            self.assertEqual(history[2]["snapshot"]["categories"], ["美股", "行业公司"])
            self.assertEqual(history[-1]["snapshot"]["categories"], [])

    def test_cls_topic_version(self):
        self.settings("cls", {"enabled": True})
        name = uuid4().hex
        link = "https://www.cls.cn/detail/" + str(uuid4().int)
        topic = {"id": "1555", "name": "A股公告速递"}
        row = dict(clock="23:59:23", body=name, link=link, important_hint=False)
        with closing(psycopg2.connect(cursor_factory=RealDictCursor)) as conn:
            run = self.new_run(conn, "cls")
            for labels in [[], [topic, topic], [topic], [], [{"id": "9999999", "name": "新话题"}]]:
                persist(
                    conn,
                    self.org,
                    "cls",
                    run,
                    dict(
                        entries=[dict(row, native_categories=labels)],
                        received_at=utc().isoformat(),
                        seen_ms=int(time.time() * 1000),
                        baseline=False,
                    ),
                    Options(),
                )
        current = self.api(ROOT + "?keyword=" + name)["items"]
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["version"], 3)
        self.assertEqual(current[0]["categories"], [])
        self.assertEqual(current[0]["native_categories"][0]["name"], "新话题")
        hist = self.api(ROOT + "/" + current[0]["id"] + "/versions")["items"]
        self.assertEqual(hist[1]["snapshot"]["categories"], ["A股", "行业公司"])

    def test_abrupt_exit_and_disk_recovery(self):
        self.settings("jin10", {"enabled": True})
        label = "recover" + uuid4().hex
        script = """import os,sys,time
from pathlib import Path
import psycopg2
from app.flash.worker import Worker
from app.flash.models import utc
w=Worker(os.environ["DP_FLASH_ORG_ID"],"jin10",Path(sys.argv[1]))
conn=psycopg2.connect()
with conn,conn.cursor() as db:
    db.execute("SELECT pg_try_advisory_lock(731040,1)")
    assert db.fetchone()[0]
    db.execute("INSERT INTO data.flash_runs(org_id,platform,trigger,status) VALUES (%s,'jin10','stream','running')",(w.org,))
w._spool(dict(entries=[dict(body=sys.argv[2],clock="11:00:00",important_hint=False)],
              received_at=utc().isoformat(),seen_ms=int(time.time()*1000),baseline=False))
os._exit(23)
"""
        with (
            tempfile.TemporaryDirectory() as directory,
            closing(psycopg2.connect(cursor_factory=RealDictCursor)) as conn,
        ):
            result = subprocess.run(
                [sys.executable, "-B", "-c", script, directory, label], timeout=30
            )
            self.assertEqual(result.returncode, 23)
            w = Worker(self.org, "jin10", Path(directory))
            w.conn = conn
            with conn, conn.cursor() as db:
                db.execute("SELECT pg_try_advisory_lock(731040,1) acquired")
                self.assertTrue(db.fetchone()["acquired"])
            w._recover()
            w.run_id = self.new_run(conn, "jin10")
            path = next(w.path.glob("*.json"))
            payload = path.read_bytes()
            w._replay()
            self.assertFalse(path.exists())
            path.write_bytes(payload)
            w._replay()
            self.assertEqual(len(self.api(ROOT + "?keyword=" + label)["items"]), 1)
            failures = self.api("/v1/collection-failures?platform=jin10")
            self.assertTrue(any(f["reason"] == "worker_exit" for f in failures))
            w._end()

    def test_worker_lifecycle(self):
        pending = queue.Queue()
        base = self.local
        stamp = utc().astimezone(SHANGHAI).strftime("%H:%M:%S")
        prefix = str(uuid4().int)[:18]
        Local.markup = (
            '<main class="f-l w-894">' + _card("cls", stamp, "baseline", prefix + "1") + "</main>"
        )

        class Loopback(Reader):
            def open(self):
                self.target = base + "/cls"
                super().open()

            def read(self, snapshot=False, *, wait_ms=0):
                if not pending.empty():
                    action = pending.get_nowait()
                    if action == "disconnect":
                        self.page.close()
                    elif action == "offline":
                        self.page.context.set_offline(True)
                    else:
                        self.page.evaluate(
                            "html=>document.querySelector('main').insertAdjacentHTML('afterbegin',html)",
                            action,
                        )
                return super().read(snapshot, wait_ms=wait_ms)

        cfg = {"enabled": True, "options": {"poll_ms": 80, "max_retries": 0, "page_size": 1}}
        self.settings(data=cfg)
        self.command("restart")

        def await_state(state):
            return _wait(self.settings, lambda r: r["state"] == state)

        def jobs():
            return self.api("/v1/collection-jobs?platform=cls")["items"]

        def errors():
            return self.api("/v1/collection-failures?platform=cls&unresolved_only=true")

        with tempfile.TemporaryDirectory() as directory:
            workers = [Worker(self.org, "cls", Path(directory), Loopback) for _ in range(2)]
            threads = [threading.Thread(target=w.serve, daemon=True) for w in workers]
            initial = Local.hits
            for thread in threads:
                thread.start()
            try:
                first = await_state("running")
                self.assertEqual(Local.hits - initial, 1)
                self.assertTrue(first["heartbeat_at"])
                # Stop only the writer. Two separate DOM changes must reach disk before release.
                root = Path(directory) / self.org / "cls"
                _wait(lambda: list(root.glob("*.json")), lambda files: not files)
                with closing(psycopg2.connect()) as blocker, blocker, blocker.cursor() as db:
                    db.execute("SELECT pg_advisory_xact_lock(731039)")
                    for i in (1, 2):
                        pending.put(
                            _card("cls", stamp, "stall" + prefix + str(i), prefix + "7" + str(i))
                        )
                        _wait(lambda: list(root.glob("*.json")), lambda files: len(files) == i, 8)
                    release = utc()
                recovered = _wait(
                    lambda: self.api(ROOT + "?keyword=stall" + prefix),
                    lambda p: len(p["items"]) == 2,
                )
                for record in recovered["items"]:
                    self.assertLess(datetime.fromisoformat(record["first_received_at"]), release)
                    revision = self.api(ROOT + "/" + record["id"] + "/versions")["items"][0]
                    self.assertGreaterEqual(
                        datetime.fromisoformat(revision["committed_at"]), release
                    )
                self.settings(data={"enabled": True, "options": {"poll_ms": 150}})
                self.assertEqual(self.settings()["options"]["page_size"], 1)
                self.command("pause")
                await_state("paused")
                self.command("resume")
                await_state("running")
                self.command("restart")
                _wait(
                    self.settings,
                    lambda s: s["state"] == "running"
                    and s["connected_at"] != first["connected_at"],
                )
                op = str(uuid4())
                sync = self.command("sync", operation_id=op)
                self.assertEqual(sync["id"], self.command("sync", operation_id=op)["id"])
                _wait(
                    jobs,
                    lambda rows: any(
                        r["id"] == sync["id"] and r["status"] == "succeeded" for r in rows
                    ),
                )
                pending.put(_card("cls", stamp, "missed" + prefix, prefix + "2"))
                _wait(
                    lambda: self.api(ROOT + "?keyword=missed" + prefix), lambda p: bool(p["items"])
                )
                now = utc().astimezone(SHANGHAI).replace(microsecond=0)
                pending.put(_card("cls", now.strftime("%H:%M:%S"), "edge" + prefix, prefix + "3"))
                _wait(lambda: self.api(ROOT + "?keyword=edge" + prefix), lambda p: bool(p["items"]))
                valid = self.command(
                    "backfill",
                    operation_id=str(uuid4()),
                    start_time=(now - timedelta(seconds=1)).isoformat(),
                    end_time=now.isoformat(),
                )
                _wait(
                    jobs,
                    lambda rows: any(
                        r["id"] == valid["id"] and r["status"] == "succeeded" for r in rows
                    ),
                )
                end = utc()
                window = {
                    "start_time": (end - timedelta(minutes=5)).isoformat(),
                    "end_time": end.isoformat(),
                }
                self.command("backfill", expected=409, operation_id=op, **window)
                job = self.command("backfill", operation_id=str(uuid4()), **window)
                error = _wait(errors, lambda es: any(e["run_id"] == job["id"] for e in es))
                gap = next(e for e in error if e["run_id"] == job["id"])
                self.assertEqual(gap["reason"], "coverage_unverified")
                self.command("retry", failure_id=gap["id"])
                _wait(
                    jobs,
                    lambda rows: any(r["id"] == job["id"] and r["attempts"] == 2 for r in rows),
                )
                active = _wait(
                    errors,
                    lambda rows: any(
                        e["run_id"] == job["id"] and e["status"] == "open" for e in rows
                    ),
                )
                outstanding = next(
                    e for e in active if e["run_id"] == job["id"] and e["status"] == "open"
                )
                self.command("close", failure_id=outstanding["id"])
                self.command("retry", failure_id=gap["id"], expected=409)
                pending.put("disconnect")
                await_state("blocked")
                failure = next(e for e in errors() if e["reason"] == "disconnected")
                self.command("retry", failure_id=failure["id"])
                await_state("running")
                self.settings(
                    data={"enabled": True, "options": {"max_retries": 1, "retry_seconds": 10}}
                )
                _wait(lambda: self.settings(), lambda row: row["options"]["max_retries"] == 1)
                time.sleep(1.5)
                pending.put("offline")
                offline = await_state("retrying")
                self.assertEqual(offline["last_error"], "offline")
                self.assertTrue(offline["next_retry_at"])
                await_state("running")
                self.command("stop")
                await_state("stopped")
                self.command("start")
                await_state("running")
                self.settings(data={"enabled": False})
                await_state("stopped")
                self.command("sync", operation_id=str(uuid4()), expected=409)
            finally:
                for w in workers:
                    w.stop.set()
                for t in threads:
                    t.join(45)
                    self.assertFalse(t.is_alive())


if __name__ == "__main__":
    unittest.main()
