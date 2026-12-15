"""No external sites, live credentials, client automation, or verification interactions."""

import asyncio
import hashlib
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import HTTPException

from app.article_detail import article_detail, read_media
from app.auth import Actor
from app.db import database
from scripts import repair_wechat_articles as repair
from scripts import wechat_decoration as ornaments
from scripts import wechat_link_store as queue
from scripts import wechat_reading_export as export
from scripts import wechat_repair_store as store
from scripts.wechat_article_detail import structure_page, verified_detail
from scripts.wechat_browser_document import CHALLENGE, read_document
from scripts.wechat_interactive import ArticleBrowser
from scripts.wechat_response import MAX_PAGE, pack_response, unpack_response
from tests import check_wechat_links as links
from tests.check_wechat_integrity import URL, _png, item, page

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12"><path fill="#E0BE75" d="M1 0L12 12Z"/></svg>'
DOT = "https://mmbiz.qpic.cn/mmbiz_svg/dot/640"
DECORATIVE = f'<section style="background-image:url({DOT});background-size:4px 4px"></section>'


def vector(payload: bytes) -> io.BytesIO:
    stream = io.BytesIO(payload)
    stream.status = 200
    stream.headers = {"Content-Type": "image/svg+xml", "Content-Length": str(len(payload))}
    return stream


def preview(body: str, account_id: str = "gh_fixture") -> str:
    footer = '<a class="other anticrawler_goto_link">前往微信查看全文</a>'
    return page(body, account_id).replace("</body>", footer + "</body>")


class PreviewTests(unittest.TestCase):
    def test_image_hints_require_explicit_evidence_and_track_independent_occurrences(self):
        texture = (
            'style="background-image:url(https://mmbiz.qpic.cn/tile);background-repeat:repeat"'
        )
        code = '<img data-src="https://mmbiz.qpic.cn/code" data-ratio="1" style="width:161px;height:161px;">'
        body = f"<section {texture}><p>扫码报名</p>{code}<span {texture}></span><p>正文 🌎</p></section>"
        article = verified_detail(item(), page(body))
        self.assertEqual(
            list(article["image_hints"].values()),
            [{"tile_chars": [7, 0]}, {"display_width": 161, "purpose": "qr"}],
        )
        self.assertEqual(article["public_text"], "扫码报名\n正文 🌎")
        normal = verified_detail(item(), page("<p>常规图片</p>" + code))
        self.assertEqual(list(normal["image_hints"].values()), [{"display_width": 161}])
        mixed = verified_detail(
            item(), page(f"<p>扫码报名</p>{code}<p>另一处</p>{code.replace('161px', '80px')}")
        )
        self.assertFalse(any(mixed.get("image_hints", {}).values()))

    def test_tiny_vector_is_not_a_regular_illustration_or_an_active_document(self):
        valid = verified_detail(item(), page(DECORATIVE + "正文"))
        self.assertEqual(list(valid["css_sizes"].values()), [[4, 4]])
        for fragment in [
            DECORATIVE.replace("4px 4px", "300px 200px"),
            DECORATIVE.replace("4px 4px", "cover"),
            DECORATIVE + f'<img data-src="{DOT}">',
            DECORATIVE + DECORATIVE.replace("4px 4px", "120px 60px"),
            DECORATIVE.replace("mmbiz_svg", "mmbiz_png"),
        ]:
            self.assertNotIn("css_sizes", verified_detail(item(), page(fragment + "正文")))
        ornaments._validate_vector(SVG)
        for payload in [
            b"<html>error</html>",
            b"<!DOCTYPE svg>" + SVG,
            SVG.replace(b"<path", b'<path onload="action()"'),
            SVG.replace(b"#E0BE75", b"url(remote)"),
            SVG.replace(b"<path", b"<script/><path"),
            SVG.replace(b'12 12"', b'1000 1000"'),
            SVG + b" " * 65536,
        ]:
            with self.assertRaisesRegex(ValueError, "invalid_wechat_decoration"):
                ornaments._validate_vector(payload)

    def test_observed_prefix_preserves_all_text_marks_and_image_positions(self):
        retained = "第 一句\n\n第 二句尚未结束\n第三句"
        doc = preview(
            '<p>第一句</p><img data-src="https://mmbiz.qpic.cn/a"><p><b>第&nbsp;二</b></p>'
        )
        article = verified_detail({**item(), "public_text": retained}, doc)
        self.assertEqual(article["public_text"], retained)
        self.assertEqual(article["detail_error"], "article_preview_only")
        layout = article["reading_layout"]
        self.assertEqual(layout["coverage"], "preview")
        self.assertEqual(layout["counts"]["preview_chars"], 5)
        self.assertEqual(layout["counts"]["retained_chars"], 8)
        self.assertEqual([slot.get("line") for slot in layout["blocks"]], [1, None, 2, 3, 4])
        mark = layout["blocks"][3]["marks"][0]
        self.assertEqual((mark["start"], mark["end"]), (0, 3))
        self.assertEqual(verified_detail(article, doc)["reading_layout"], layout)

    def test_only_the_real_footer_marks_a_preview_and_replay_is_stable(self):
        doc = page("<p>" + "测" * 400 + "</p>").replace(
            "</body>", """<script>var tag='<a class="anticrawler_goto_link">';</script></body>"""
        )
        self.assertNotIn("coverage", verified_detail(item(), doc)["reading_layout"])
        doc = preview("<p>短内容</p>")
        edition = verified_detail(item(), doc)
        self.assertEqual(edition["reading_layout"], verified_detail(edition, doc)["reading_layout"])
        with self.assertRaisesRegex(ValueError, "article_layout_conflict"):
            store.guard_edition(dict(layout={"schema": 1}, body_text="短内容"), edition)

    def test_reject_different_text_and_ambiguous_image_boundaries(self):
        doc = preview('<p>开头</p><img data-src="https://mmbiz.qpic.cn/a">')
        for previous, error in [
            ("不同", "article_text_conflict"),
            ("开头含下文", "article_layout_conflict"),
        ]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                verified_detail({**item(), "public_text": previous}, doc)


class DocumentStream:
    """Deliver response events in browser order. The reader may only listen and navigate."""

    def __init__(self, events):
        self.main_frame = object()
        self.handlers = {}
        self.events = events

    def on(self, name, fn):
        self.handlers[name] = fn

    def remove_listener(self, name, fn):
        assert self.handlers.pop(name) is fn

    async def goto(self, url, **kwargs):
        assert url == URL
        for event in self.events:
            if event == "close":
                self.handlers["close"](self)
            else:
                if event.frame == "main":
                    event.frame = self.main_frame
                self.handlers["response"](event)


def response(url=URL, status=200, body=None, frame="main", mime="text/html", size=""):
    return SimpleNamespace(
        frame=frame,
        request=SimpleNamespace(resource_type="document", method="GET"),
        url=url,
        status=status,
        header_value=AsyncMock(side_effect=[mime, size]),
        body=AsyncMock(return_value=body or page().encode()),
    )


class DocumentTests(unittest.IsolatedAsyncioTestCase):
    async def test_operator_returns_same_document_without_an_extra_get(self):
        challenge = response("https://mp.weixin.qq.com" + CHALLENGE + "?target=private")
        iframe = response("https://example.invalid/challenge", frame="child")
        doc = response()
        fake = DocumentStream([response(status=302), challenge, iframe, doc])
        events = []
        result = await read_document(fake, URL, events.append)
        self.assertEqual(events, ["verification_waiting"])
        self.assertEqual(result, page().encode())
        challenge.body.assert_not_called()
        iframe.body.assert_not_called()
        doc.body.assert_awaited_once()
        self.assertFalse(fake.handlers)
        saved = pack_response(result.decode(), URL, source="browser")
        self.assertEqual(saved["status"], 200)
        self.assertTrue(saved["captured_at"])
        self.assertEqual(unpack_response(saved, URL), page())

    async def test_http_200_challenge_is_not_the_article(self):
        fake = DocumentStream([response(body="请完成验证".encode()), response()])
        events = []
        self.assertEqual(await read_document(fake, URL, events.append), page().encode())
        self.assertEqual(events, ["verification_waiting"])

    async def test_ignore_iframes_cancel_or_timeout_and_remove_listeners(self):
        for messages, reason in ((["close"], "verification_cancelled"), ([], None)):
            fake = DocumentStream(messages)
            if reason:
                with self.assertRaisesRegex(ValueError, reason):
                    await read_document(fake, URL)
            else:
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(read_document(fake, URL), 0.05)
            self.assertFalse(fake.handlers)

    async def test_ignore_foreign_navigation_and_invalid_bodies(self):
        for event, reason in [
            (response("https://other.invalid/s/abc"), "browser_unexpected_origin"),
            (response("https://mp.weixin.qq.com/unrelated"), "browser_unexpected_document"),
            (response(links.LONG), "article_identity_mismatch"),
            (response(status=403), "browser_http_403"),
            (response(mime="application/json"), "browser_unexpected_document"),
            (response(size=str(MAX_PAGE + 1)), "response_too_large"),
            (response(body=b"\xff"), "article_encoding_invalid"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                await read_document(DocumentStream([event]), URL)
            if reason != "article_encoding_invalid":
                event.body.assert_not_called()


class BridgeTests(unittest.TestCase):
    def test_pipe_keeps_batch_but_never_inherits_data_credentials(self):
        data = page().encode()
        header = json.dumps(dict(event="article_received", size=len(data))).encode() + b"\n"
        child = Mock(
            stdin=io.BytesIO(),
            stdout=io.BytesIO(b'{"event":"verification_waiting"}\n' + (header + data) * 2),
        )
        events = []
        with (
            patch.dict(
                os.environ,
                PGPASSWORD="private",
                OBJECT_SECRET_KEY="private",
                DP_WECHAT_BROWSER_PYTHON=os.path.abspath(__file__),
            ),
            patch("scripts.wechat_interactive.subprocess.Popen", return_value=child) as start,
        ):
            browser = ArticleBrowser()
            for _ in range(2):
                self.assertEqual(browser.read(URL + "?key=private", 15, events.append), page())
            self.assertEqual(events, ["verification_waiting"])
            self.assertNotIn(b"private", child.stdin.getvalue())
            self.assertEqual(start.call_count, 1)
            self.assertNotIn("PGPASSWORD", start.call_args.kwargs["env"])
            self.assertNotIn("OBJECT_SECRET_KEY", start.call_args.kwargs["env"])
            browser.close()
            self.assertTrue(child.stdin.closed)
            self.assertTrue(child.stdout.closed)

    def test_failed_or_truncated_private_pipe_never_supplies_a_page(self):
        for reply, reason in [
            (b'{"event":"failed","error":"verification_timeout"}\n', "verification_timeout"),
            (b'{"event":"article_received","size":20}\nbody', "browser_truncated_reply"),
            (b'{"event":"article_received","size":9000000}\n', "browser_invalid_reply"),
            (b"not-json\n", "browser_disconnected"),
        ]:
            b = ArticleBrowser()
            b.child = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(reply))
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                b.read(URL, 15, Mock())
            b.close()

    def test_only_a_challenge_and_a_permitted_mode_can_open_a_window(self):
        with redirect_stderr(io.StringIO()):
            for mode in [
                [],
                ["--inspect", "--media-only"],
                ["--inspect", "--reparse"],
                ["--inspect", "--html-file", "file.html"],
                ["--inspect", "--verification-timeout", "1"],
            ]:
                with self.assertRaises(SystemExit):
                    repair.options(["--content-id", str(uuid4()), "--verify-in-browser", *mode])
        args = repair.options(["--pending-verification", "--inspect"])
        self.assertTrue(args.verify_in_browser)
        args.browser = Mock()
        row = dict(
            id=None,
            source_url=URL,
            external_content_id="OfflineTest",
            title="",
            version=0,
            account=links.ACCOUNT,
            external_account_id="gh_fixture",
            published_at=None,
            body_text="",
            has_html=False,
        )
        with patch.object(repair, "request_page", side_effect=ValueError("redirect")):
            self.assertEqual(repair.process(row, args)["error"], "redirect")
        with patch.object(repair, "request_page", return_value=page()):
            self.assertEqual(repair.process(row, args)["source"], "http")
        args.browser.read.assert_not_called()
        with (
            patch.object(repair, "request_page", side_effect=ValueError("verification_required")),
            patch.object(repair, "progress"),
        ):
            args.browser.read.return_value = page().replace("gh_fixture", "other")
            self.assertEqual(repair.process(row, args)["error"], "article_publisher_mismatch")
            args.browser.read.return_value = page()
            self.assertEqual(repair.process(row, args)["source"], "browser")

    def test_worker_is_opt_in_bounded_and_preserves_transport_contract(self):
        with (
            patch.dict(
                os.environ, DP_WECHAT_VERIFY_IN_BROWSER="0", DP_WECHAT_VERIFICATION_TIMEOUT="90"
            ),
            patch.object(export, "request_page", side_effect=ValueError("verification_required")),
            patch.object(export, "ArticleBrowser") as start,
            patch.object(export, "progress"),
        ):
            self.assertEqual(
                export.reading_export(links.PAYLOAD, classify_verification=True)["readingError"],
                "verification_required",
            )
            os.environ["DP_WECHAT_VERIFY_IN_BROWSER"] = "1"
            self.assertEqual(export.reading_export(links.PAYLOAD)["readingError"], "redirect")
            start.assert_not_called()
            start.return_value.read.return_value = page()
            self.assertEqual(
                export.reading_export(links.PAYLOAD, classify_verification=True)["readingPage"],
                {"source": "browser", "html": page()},
            )
            start.return_value.read.side_effect = ValueError("verification_cancelled")
            self.assertEqual(
                export.reading_export(links.PAYLOAD, classify_verification=True)["readingError"],
                "verification_required",
            )
            self.assertEqual(start.return_value.close.call_count, 2)
            os.environ["DP_WECHAT_VERIFICATION_TIMEOUT"] = "700"
            self.assertEqual(
                export.reading_export(links.PAYLOAD, classify_verification=True)["readingError"],
                "verification_required",
            )
            self.assertEqual(start.call_count, 2)

    def test_cancellation_does_not_open_the_next_article(self):
        rows = [{"id": str(uuid4()), "version": 1, "has_html": False} for _ in range(2)]
        out = io.StringIO()
        with (
            patch.object(store, "targets", return_value=rows),
            patch.object(repair, "ArticleBrowser") as browser,
            patch.object(
                repair,
                "process",
                return_value=dict(phase="verification", error="verification_cancelled"),
            ) as process,
            redirect_stdout(out),
        ):
            self.assertEqual(repair.main(["--pending-verification", "--apply"]), 1)
            self.assertEqual(json.loads(out.getvalue())["remaining"], 1)
            process.assert_called_once()
            browser.return_value.close.assert_called_once()


@unittest.skipUnless(os.getenv("WEIXINMP_TEST_DATABASE") == "1", "isolated database only")
class RecoveryTests(unittest.TestCase):
    def test_pending_refresh_survives_offline_and_media_replay_of_older_html(self):
        _, link, cid = self.legacy()
        scope = ["--content-id", str(cid), "--apply"]

        def current(pending=False):
            return store.targets([str(cid)], None, None, None, 1, None, False, pending)

        doc = page(f"<p>{links.BODY}</p>", link["accountId"])
        cdn = Mock()
        cdn.open.side_effect = lambda *a, **kw: _png()
        refresh = repair.options([*scope, "--refresh"])
        with (
            patch.object(repair, "request_page", return_value=doc),
            patch("app.media_archive.build_opener", return_value=cdn),
        ):
            first = repair.process(current()[0], refresh)
        self.assertNotIn("error", first, first)
        self.assertEqual(current(True), [])
        with patch.object(repair, "request_page", side_effect=ValueError("verification_required")):
            deferred = repair.process(current()[0], refresh)
        self.assertEqual(deferred["phase"], "deferred")
        self.assertTrue(current(True)[0]["has_html"])
        resume = repair.options([*scope, "--pending-verification"])
        resume.browser = Mock()
        resume.browser.read.return_value = doc
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", side_effect=AssertionError),
            patch.object(repair, "progress"),
        ):
            for mode in ("--reparse", "--media-only"):
                local = repair.process(current(True)[0], repair.options([*scope, mode]))
                self.assertNotIn("error", local, local)
                self.assertEqual(local["requests"], 0)
                self.assertEqual(current(True)[0]["issue"], "verification_required")
            completed = repair.process(current(True)[0], resume)
        self.assertNotIn("error", completed, completed)
        resume.browser.read.assert_called_once()
        self.assertEqual(completed["source"], "browser")
        self.assertEqual(completed["new_versions"], 0)
        self.assertEqual(completed["transfers"], 0)
        self.assertEqual(current(True), [])

    def test_display_enrichment_uses_the_same_version_and_identical_file(self):
        sid, link, cid = self.legacy()

        def current():
            return store.targets([str(cid)], None, None, None, 1, None, False)[0]

        start = '<section style="background-image:url(https://mmbiz.qpic.cn/texture);background-repeat:repeat">'
        picture = '<img data-src="https://mmbiz.qpic.cn/logo" style="width:120px !important">'
        doc = page(f"{start}{picture}<p>{links.BODY}</p></section>", link["accountId"])
        args = repair.options(["--content-id", str(cid), "--apply", "--refresh"])
        cdn = Mock()
        cdn.open.side_effect = lambda *a, **kw: _png()

        def previous(*args, **kwargs):
            result = structure_page(*args, **kwargs)
            result.pop("image_hints")
            return result

        with (
            patch.object(repair, "request_page", return_value=doc),
            patch("app.media_archive.build_opener", return_value=cdn),
            patch.object(repair, "structure_page", side_effect=previous),
        ):
            result = repair.process(current(), args)
        self.assertNotIn("error", result, result)
        args = repair.options(["--content-id", str(cid), "--apply", "--reparse", "--verify-files"])
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", side_effect=AssertionError),
        ):
            for _ in range(2):
                enriched = repair.process(current(), args)
                self.assertNotIn("error", enriched, enriched)
                self.assertEqual(
                    (enriched["version"], enriched["new_versions"], enriched["transfers"]),
                    (2, 0, 0),
                )
        with database() as cur:
            cur.execute("SELECT org_id,created_by FROM data.sources WHERE id=%s", (sid,))
            owner = cur.fetchone()
        detail = article_detail(cid, Actor(owner["org_id"], owner["created_by"], "admin"), 2)
        self.assertEqual(detail.content_blocks[0].background_chars, len(links.BODY))
        self.assertEqual(detail.content_blocks[1].display_width, 120)
        self.assertEqual(detail.content_blocks[1].width, 512)
        self.assertIsNone(detail.source_preview)

    def test_retry_saves_inert_original_without_exposing_decoration_as_an_image(self):
        sid, link, cid = self.legacy()

        def current():
            return store.targets([str(cid)], None, None, None, 1, None, False)[0]

        args = repair.options(["--content-id", str(cid), "--apply", "--refresh"])
        doc = preview(DECORATIVE + f"<p>{links.BODY[:12]}</p>", link["accountId"])
        cdn = Mock()
        cdn.open.side_effect = lambda *a, **kw: _png()
        vectors = Mock()
        vectors.open.side_effect = lambda *a, **kw: vector(b"<html>error</html>")
        with (
            patch.object(repair, "request_page", return_value=doc),
            patch("app.media_archive.build_opener", return_value=cdn),
            patch.object(ornaments, "build_opener", return_value=vectors),
        ):
            failed = repair.process(current(), args)
        self.assertEqual(failed["failed"], {"invalid_wechat_decoration": 1})
        self.assertEqual(failed["archived"], {"raw": 1, "cover": 1})
        self.assertEqual(current()["issue"], "wechat_archive_incomplete")
        args = repair.options(
            ["--content-id", str(cid), "--apply", "--media-only", "--verify-files"]
        )
        vectors.open.side_effect = lambda *a, **kw: vector(SVG)
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", side_effect=AssertionError),
            patch.object(ornaments, "build_opener", return_value=vectors),
        ):
            fixed = repair.process(current(), args)
            repeat = repair.process(current(), args)
        self.assertNotIn("error", fixed, fixed)
        self.assertNotIn("error", repeat, repeat)
        self.assertEqual(fixed["archived"], {"decoration": 1})
        self.assertEqual((repeat["requests"], repeat["transfers"], repeat["version"]), (0, 0, 2))
        self.assertEqual(current()["issue"], "article_preview_only")
        with database() as cur:
            cur.execute("SELECT org_id,created_by FROM data.sources WHERE id=%s", (sid,))
            owner = cur.fetchone()
            cur.execute(
                """SELECT id,sha256,media_type,presentation FROM data.content_objects
                   WHERE content_id=%s AND version=2 AND presentation->>'role'='decoration' AND status='ready'""",
                (cid,),
            )
            stored = cur.fetchone()
        self.assertEqual(stored["sha256"], hashlib.sha256(SVG).hexdigest())
        self.assertEqual(stored["media_type"], "application/octet-stream")
        self.assertEqual(stored["presentation"]["css_size"], [4, 4])
        actor = Actor(owner["org_id"], owner["created_by"], "admin")
        detail = article_detail(cid, actor, None)
        self.assertEqual(detail.image_count, 0)
        self.assertEqual(detail.content_status, "partial")
        self.assertEqual(detail.cover.source, "original")
        self.assertEqual([b.type for b in detail.content_blocks], ["paragraph"])
        for variant in ("original", "thumbnail"):
            with self.assertRaises(HTTPException) as failure:
                read_media(cid, 2, stored["id"], actor, variant=variant)
            self.assertEqual(failure.exception.status_code, 404)

    def test_worker_only_labels_an_explicit_browser_handoff(self):
        with patch.object(export, "request_page", return_value=page()):
            for classified in (True, False):
                doc = export.reading_export(links.PAYLOAD, classify_verification=classified)
                self.assertEqual(doc["readingPage"], page())
        for invalid in (
            {"source": "file", "html": page()},
            {"source": "browser", "html": None},
            {"source": "browser", "html": page(), "headers": {}},
        ):
            with self.assertRaisesRegex(ValueError, "article_page_invalid"):
                queue.parse_page({}, invalid)

    def test_worker_quality_marks_previews_even_on_a_cache_hit(self):
        fixture = links.StoreTest()
        sid, link = fixture.fixture()

        def claimed():
            job = queue.dispatch(dict(op="claim", ids=[fixture.enqueue(sid)]))["job"]
            link["rendered"] = dict(text=links.BODY, publishedAt="2026年12月9日 15:35")
            queue.handoff(job, link)
            return job

        job = claimed()
        document = preview(f"<p>{links.BODY[:16]}</p>", link["accountId"])
        queue.dispatch(dict(op="detail", job=job, page={"source": "browser", "html": document}))
        with database() as cur:
            cur.execute(
                "SELECT pending->'web_response' AS capture FROM data.wechat_link_jobs WHERE job_id=%s",
                (job["id"],),
            )
            capture = cur.fetchone()["capture"]
        self.assertEqual(capture["source"], "browser")
        self.assertEqual(unpack_response(capture, link["url"]), document)
        queue.ingest(job)
        cdn = Mock()
        cdn.open.side_effect = lambda *a, **kw: _png()
        with patch("app.media_archive.build_opener", return_value=cdn):
            receipt = queue.archive(job)
        self.assertFalse(receipt["failures"])
        quality = receipt["quality"]
        self.assertEqual(quality["media_status"], "detail_unavailable")
        self.assertEqual(quality["detail_error"], "article_preview_only")
        self.assertEqual(quality["body_chars"], len(links.BODY))
        queue.dispatch(
            dict(
                op="complete",
                payload=dict(
                    job_id=job["id"],
                    attempt=job["attempt"],
                    collector_type="weixinmp_v1",
                    quality=quality,
                ),
            )
        )
        cached = queue.precheck(claimed())
        self.assertEqual(cached["phase"], "done")
        self.assertEqual(cached["quality"]["detail_error"], "article_preview_only")

    def legacy(self):
        fixture = links.StoreTest()
        sid, link = fixture.fixture()
        job_id = fixture.enqueue(sid)
        job = queue.dispatch(dict(op="claim", ids=[job_id]))["job"]
        link["rendered"] = dict(text=links.BODY, publishedAt="2026年12月9日 15:35")
        queue.handoff(job, link)
        queue.retain_text(job, "verification_required")
        queue.ingest(job)
        result = queue.archive(job)
        cid = queue.dispatch(
            dict(
                op="complete",
                payload=dict(
                    job_id=job_id,
                    attempt=job["attempt"],
                    collector_type="weixinmp_v1",
                    quality=result["quality"],
                ),
            )
        )["content_id"]
        return sid, link, cid

    def test_preview_checkpoint_and_api_never_imply_full_success(self):
        sid, link, cid = self.legacy()

        def current(pending=False):
            return store.targets([str(cid)], None, None, None, 1, None, False, pending)

        row = current(True)[0]
        with patch.object(repair, "request_page", side_effect=AssertionError):
            result = repair.process(row, repair.options(["--content-id", str(cid), "--apply"]))
        self.assertEqual(
            (result["source"], result["phase"], result["requests"]), ("checkpoint", "deferred", 0)
        )
        self.assertEqual(current(True)[0]["issue"], "verification_required")
        options = repair.options(
            ["--content-id", str(cid), "--pending-verification", "--apply", "--verify-files"]
        )
        options.browser = Mock()
        options.browser.read.return_value = preview(
            f'<img data-src="https://mmbiz.qpic.cn/a"><p>{links.BODY[:15]}</p>', link["accountId"]
        )
        cdn = Mock()
        cdn.open.side_effect = lambda *a, **kw: _png()
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch.object(repair, "progress"),
            patch("app.media_archive.build_opener", return_value=cdn),
        ):
            result = repair.process(row, options)
        self.assertNotIn("error", result, result)
        self.assertEqual((result["version"], result["warning"]), (2, "article_preview_only"))
        self.assertEqual(current(True), [])
        active = current()[0]
        self.assertEqual(active["issue"], "article_preview_only")
        self.assertEqual(active["body_text"], row["body_text"])
        with database() as cur:
            cur.execute("SELECT org_id,created_by FROM data.sources WHERE id=%s", (sid,))
            owner = cur.fetchone()
            cur.execute(
                """SELECT presentation#>>'{processing,verification}' AS state FROM data.content_objects
                 WHERE content_id=%s AND version=1 AND kind='raw'""",
                (cid,),
            )
            self.assertEqual(cur.fetchone()["state"], "superseded")
        actor = Actor(owner["org_id"], owner["created_by"], "admin")
        original = article_detail(cid, actor, 1)
        self.assertNotIn("source_preview", original.model_dump())
        latest = article_detail(cid, actor, None)
        self.assertEqual(latest.content_status, "partial")
        self.assertEqual(latest.source_preview.visible_chars, 15)
        self.assertEqual(latest.source_preview.retained_chars, len(links.BODY) - 15)
        self.assertEqual([b.type for b in latest.content_blocks], ["image", "paragraph"])
        self.assertEqual(latest.body_text, original.body_text)
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", side_effect=AssertionError),
        ):
            replay = repair.process(active, options)
        self.assertNotIn("error", replay, replay)
        self.assertEqual(
            (replay["requests"], replay["transfers"], replay["new_versions"]), (0, 0, 0)
        )
        options.browser.read.assert_called_once()

    def test_interrupted_wait_then_repair_preserves_id_and_replays_browser_response(self):
        _, link, cid = self.legacy()

        def find(only):
            return store.targets([str(cid)], None, None, None, 1, None, False, only)

        row = find(True)[0]
        self.assertEqual(row["version"], 1)
        raw = page(
            f'<p>{links.BODY}</p><img data-src="https://mmbiz.qpic.cn/image">',
            account_id=link["accountId"],
        )
        options = repair.options(
            ["--pending-verification", "--content-id", str(cid), "--apply", "--verify-files"]
        )
        options.browser = Mock()

        def wait(url, timeout, notify):
            notify("verification_waiting")
            with database() as cur:
                cur.execute(
                    "SELECT presentation#>>'{processing,verification}' AS state FROM data.content_objects WHERE content_id=%s AND version=1 AND kind='raw'",
                    (cid,),
                )
                self.assertEqual(cur.fetchone()["state"], "waiting")
            raise ValueError("verification_timeout")

        options.browser.read.side_effect = wait
        cdn = Mock()
        cdn.open.side_effect = lambda *a, **kw: _png()
        with (
            patch.object(repair, "request_page", side_effect=ValueError("verification_required")),
            patch.object(repair, "progress"),
            patch("app.media_archive.build_opener", return_value=cdn),
        ):
            stopped = repair.process(row, options)
            self.assertEqual(stopped["error"], "verification_timeout", stopped)
            self.assertEqual(stopped["new_versions"], 0)
            self.assertEqual(stopped["verification"], "timed_out")
            row = find(True)[0]
            self.assertEqual(row["issue"], "verification_timeout")

            def resume(url, timeout, notify):
                notify("verification_waiting")
                return raw

            options.browser.read.side_effect = resume
            complete = repair.process(row, options)
        self.assertNotIn("error", complete, complete)
        self.assertEqual(complete["source"], "browser")
        self.assertEqual(complete["verification"], "returned")
        self.assertEqual(complete["archived"], dict(raw=1, image=1, cover=1))
        self.assertEqual(complete["version"], 2)
        self.assertEqual(find(True), [])
        live = find(False)[0]
        doc, meta = store.saved_response(live, URL)
        self.assertEqual(doc, raw)
        self.assertEqual(meta["source"], "browser")
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", side_effect=AssertionError),
        ):
            replay = repair.process(live, options)
        self.assertNotIn("error", replay, replay)
        self.assertEqual(options.browser.read.call_count, 2)
        self.assertEqual(
            (replay["requests"], replay["transfers"], replay["new_versions"]), (0, 0, 0)
        )
        with database() as cur:
            cur.execute(
                "SELECT version,reading_repair FROM data.content_versions WHERE content_id=%s ORDER BY version",
                (cid,),
            )
            versions = cur.fetchall()
            self.assertEqual([v["version"] for v in versions], [1, 2])
            self.assertTrue(versions[1]["reading_repair"])
            for table in ("speech_jobs", "content_processing_runs"):
                cur.execute(
                    f"SELECT 1 FROM data.{table} WHERE content_id=%s AND "
                    + ("version" if table == "speech_jobs" else "input_content_version")
                    + "=2",
                    (cid,),
                )
                self.assertIsNone(cur.fetchone())
