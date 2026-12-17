"""Offline parser and isolated, version-preserving WeChat replay checks."""

import json
import os
import unittest
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import Mock, patch
from uuid import uuid4

from botocore.exceptions import ClientError
from PIL import Image, ImageDraw, ImageOps

from app import object_store
from app.article_detail import _blocks
from app.db import database
from app.reading import presentation
from scripts import audit_wechat_articles as audit
from scripts import persist_wechat_history as history
from scripts import repair_wechat_articles as repair
from scripts import wechat_repair_store as store
from scripts.wechat_article_detail import verified_detail
from scripts.wechat_articles import MEDIA_VERSION
from scripts.wechat_cover import same_illustration
from scripts.wechat_identity import bind
from scripts.wechat_layout import asset_reference
from scripts.wechat_media import video_metadata
from scripts.wechat_reading_export import request_page
from scripts.wechat_response import pack_response, public_link, unpack_response
from tests import check_wechat_links as links
from tests.check_reading import asset

URL = "https://mp.weixin.qq.com/s/OfflineTest"
CDN = "https://mmbiz.qpic.cn/"
BODY = f'<p>前文</p><img data-src="{CDN}a"><p>后文</p><img src="{CDN}a">'


def page(body: str = BODY, account_id: str = "gh_fixture", url: str = URL) -> str:
    return f"""<html><head><meta property="og:image" content="{CDN}cover"></head>
    <body><h1 id="activity-name">演示文章</h1>
    <script>
    var msg_link = "{url}";
    var user_name = "{account_id}";
    var ct = "1796801700";
    var msg_cdn_url = "{CDN}cover";
    </script>
    <a id="js_name">{links.ACCOUNT}</a><div id="js_content">{body}</div>
    <img src="{CDN}outside"></body></html>"""


def item() -> dict:
    return dict(
        account=links.ACCOUNT,
        title="演示文章",
        article_id="OfflineTest",
        article_url=URL,
        media_version=MEDIA_VERSION,
        collector_account_id="gh_fixture",
    )


class IntegrityTests(unittest.TestCase):
    def test_capture_identity_size_and_bad_pages(self):
        protected = URL + "?key=hidden&uin=private"
        self.assertEqual(public_link(protected), URL)
        raw = pack_response(page(), protected)
        self.assertEqual(unpack_response(raw, URL), page())
        for data, link in [
            ({**raw, "size": 1}, URL),
            ({**raw, "sha256": "0"}, URL),
            (raw, URL + "2"),
            ({**raw, "gzip_base64": "x"}, URL),
        ]:
            with self.assertRaisesRegex(ValueError, "article_response_corrupt"):
                unpack_response(data, link)
        for src, reason in [
            ("<html>环境异常，请完成验证</html>", "verification_required"),
            (page().replace("</html>", ""), "article_page_truncated"),
            (page("中文\ufffd"), "article_encoding_invalid"),
            (page('<img src="data:image/png;base64,AA">'), "article_media_unresolved"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                verified_detail(item(), src)
        for code, src in [(200, "验证后继续访问"), (302, "")]:
            reply = dict(code=code, page=src, target="/mp/wappoc_appmsgcaptcha")
            evidence = {}
            with (
                patch("scripts.wechat_reading_export.verify.shell_path", return_value="pwsh"),
                patch(
                    "scripts.wechat_reading_export.subprocess.run",
                    return_value=Mock(stdout=json.dumps(reply)),
                ),
                self.assertRaisesRegex(ValueError, "verification_required"),
            ):
                request_page(URL, evidence)
            self.assertEqual(evidence["http_status"], code)

    def test_full_signature_required_for_long_link_with_short_canonical(self):
        fields = 'var biz = "ABC" || "";\nvar mid = "32";\nvar idx = "1";\nvar sn = "foo";\n'
        article = dict(item(), article_id="ABC:32:1", article_url=links.LONG)
        self.assertTrue(verified_detail(article, fields + page())["assets"])
        for bad in ("ABC", "32", "foo"):
            with self.assertRaisesRegex(ValueError, "article_identity_mismatch"):
                verified_detail(article, fields.replace(bad, "other") + page())
        raw = pack_response(page(), links.LONG)
        with self.assertRaisesRegex(ValueError, "article_response_corrupt"):
            unpack_response(raw, links.LONG.replace("foo", "wrong"), aliases=["ABC:32:1"])
        with self.assertRaisesRegex(ValueError, "article_response_corrupt"):
            unpack_response(raw, URL)
        self.assertEqual(unpack_response(raw, URL, aliases=["ABC:32:1"]), page())

    def test_lazy_css_gif_refs_and_inline_posters(self):
        html = page(f"""<h5>标题</h5><p><em>甲</em><b>乙</b>
        <img src="data:," data-src="{CDN}gif" data-type="gif" data-w="512" data-ratio="0.5">
        <img srcset="{CDN}tiny 1x, {CDN}big 2x" alt="扫码">
        <figure style="background-image:url('{CDN}bg')"><figcaption>图说</figcaption></figure>
        <video poster="{CDN}poster"><source src="https://mpvideo.qpic.cn/demo.mp4"></video>
        <template><img src="{CDN}hidden"></template><p>结尾</p>""")
        article = verified_detail(item(), html)
        layout = article["reading_layout"]
        self.assertEqual(layout["counts"]["image_slots"], 3)
        self.assertEqual(layout["counts"]["hidden"], 1)
        self.assertEqual(layout["counts"]["backgrounds"], 1)
        self.assertEqual(layout["counts"]["video_slots"], 1)
        grouped = {a["url"]: a for a in article["assets"]}
        self.assertEqual(grouped[CDN + "gif"]["format_hint"], "gif")
        self.assertEqual(grouped[CDN + "gif"]["source_ratio"], 0.5)
        self.assertEqual(grouped[CDN + "big"]["purpose"], "qr")
        self.assertNotIn(CDN + "outside", grouped)
        self.assertNotIn(CDN + "hidden", grouped)
        poster = asset("poster", asset_reference(grouped[CDN + "poster"]))
        video = asset(
            "video",
            asset_reference(grouped["https://mpvideo.qpic.cn/demo.mp4"]),
            poster_ref=poster["presentation"]["ref"],
        )
        _, blocks = _blocks(article["public_text"], layout, [poster, video])
        self.assertEqual(blocks[0].level, 5)
        self.assertEqual(str(blocks[-2].poster_media_id), poster["id"])
        self.assertIn(poster["id"], blocks[-2].poster_url)
        self.assertEqual(blocks[-1].text, "结尾")

    def test_scoped_video_metadata(self):
        html = """video_page_infos: [
            {video_id: 'a', cover_url:'https://mmbiz.qpic.cn/p?wx_fmt=png',
             mp_video_trans_info:[{url:'https://mpvideo.qpic.cn/1.mp4?auth_key=private'}]},
            {video_id:'b', mp_video_trans_info:[
              {url:'https://example.net/2.mp4'},{url:'https://mpvideo.qpic.cn/3.mp4'}]},
            {video_id:'c', is_mp_video_forbid: 1,cover_url:'https://mmbiz.qpic.cn/ignored'}
            ], other: [{video_id:'d',cover_url:'https://mmbiz.qpic.cn/other'}]"""
        self.assertEqual(
            video_metadata(html),
            {
                "a": {"poster": "https://mmbiz.qpic.cn/p?wx_fmt=png"},
                "b": {"video": "https://mpvideo.qpic.cn/3.mp4"},
            },
        )
        self.assertFalse(video_metadata(html.split("], other")[0]))
        body = '<iframe class="video" data-mpvid="a"></iframe><mpvideo vid="b"></mpvideo>'
        parsed = verified_detail(item(), page(body).replace("</script>", html + "</script>"))
        self.assertEqual(
            [a["role"] for a in parsed["assets"]], ["player", "poster", "video", "cover"]
        )
        self.assertNotIn("private", json.dumps(parsed["assets"]))
        self.assertEqual(parsed["reading_layout"]["counts"]["video_slots"], 2)

    def test_cover_crop_and_false_positives(self):
        def png(image):
            f = BytesIO()
            image.save(f, "PNG")
            return f.getvalue()

        image = Image.new("RGB", (360, 528), "white")
        drawing = ImageDraw.Draw(image)
        for i in range(0, 500, 36):
            drawing.ellipse((i // 2, i, i // 2 + 138, i + 93), fill=(20 + i // 3, 60, 110))
        cover = ImageOps.fit(image, (320, 160), centering=(0.43, 0.43))
        self.assertTrue(same_illustration(png(cover), png(image)))
        self.assertFalse(same_illustration(png(ImageOps.invert(cover)), png(image)))
        self.assertFalse(same_illustration(_png().getvalue(), _png().getvalue()))
        self.assertFalse(same_illustration(b"not an image", png(image)))

    def test_text_only_cover_choices_and_status(self):
        source = page("<p>一段话</p>").replace("var msg_cdn_url", "var other")
        article = verified_detail(item(), source)
        self.assertEqual(article["assets"][0]["cover_source"], "share")
        self.assertEqual(article["reading_layout"]["counts"]["image_slots"], 0)
        files = [
            asset("poster"),
            asset("image", position=2, purpose="qr", width=512, height=512),
            asset("image", position=3, width=400, height=680),
            asset("cover", cover_source="share"),
        ]
        self.assertEqual(presentation("wechat", 1, files)["cover"].source, "share")
        self.assertEqual(presentation("wechat", 1, files[:3])["cover"].source, "inline")
        self.assertEqual(presentation("wechat", 1, files[:2])["cover"].source, "video_poster")
        self.assertEqual(presentation("wechat", 1, [])["content_status"], "ready")
        self.assertEqual(
            presentation("wechat", 1, [], incomplete=True)["content_status"], "partial"
        )
        self.assertEqual(
            presentation("wechat", 1, [asset("cover", status="pending")])["content_status"],
            "partial",
        )
        self.assertEqual(presentation("douyin", 1, files[:3])["cover"].source, "video_poster")

    def test_guard_against_downgrade(self):
        article = verified_detail(item(), page())
        self.assertEqual(article["reading_layout"]["counts"]["image_files"], 1)
        self.assertEqual(article["reading_layout"]["counts"]["image_slots"], 2)
        row = dict(
            body_text="前文\n后文", assets=article["assets"], layout=article["reading_layout"]
        )
        for key, value in [
            ("assets", []),
            ("public_text", "前文"),
            ("reading_layout", {"blocks": []}),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                store.guard_edition(row, {**article, key: value})

    def test_media_only_inspection_separates_references_from_downloads(self):
        external = verified_detail(item(), page('<img src="https://example.org/a.png">'))
        row = dict(id=str(uuid4()), version=2, assets=external["assets"], has_html=True)
        args = repair.options(["--content-id", row["id"], "--media-only", "--inspect"])
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch.object(store, "media_jobs", side_effect=AssertionError),
        ):
            result = repair.process(row, args)
            self.assertEqual(result["references"], {"image": 1, "cover": 1})
            self.assertEqual(result["reference_only"], 1)
            self.assertEqual(result["transfers"], 0)
            missing = repair.process(dict(row, assets=[]), args)
            self.assertEqual(missing["error"], "no_media_manifest")

    def test_audit_recomputes_version_bound_ids_for_images_covers_and_references(self):
        html = page(BODY + '<img src="https://example.org/a.png">')
        manifest = verified_detail(item(), html)["assets"]
        row = dict(id="article", version=1, source_id="source", manifest=manifest)
        keys = dict(history.media_target("wechat/source/article/v1", a) for a in manifest)
        objects = [dict(id=oid) for oid in keys]
        self.assertEqual(len(keys), 3)
        self.assertEqual(sum(k is None for k in keys.values()), 1)
        self.assertEqual(audit._association_errors(row, objects, keys), 0)
        self.assertEqual(audit._association_errors(row, objects[:-1], keys), 1)
        self.assertEqual(audit._association_errors(row, [*objects, {"id": "extra"}], {}), 1)
        self.assertEqual(audit._association_errors(dict(row, version=2), objects, {}), 6)
        keys[objects[0]["id"]] = "other-version/file"
        self.assertEqual(audit._association_errors(row, objects, keys), 1)

    def test_retry_transient_but_stop_on_captcha(self):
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
        args = repair.options(["--source-id", str(uuid4()), "--url", URL, "--inspect"])
        with (
            patch.object(repair, "request_page", side_effect=[ValueError("http_503"), page()]),
            patch.object(repair.time, "sleep"),
        ):
            report = repair.process(row, args)
        self.assertEqual((report["phase"], report["requests"]), ("inspect", 2))
        with patch.object(repair, "request_page", side_effect=ValueError("verification_required")):
            report = repair.process(row, args)
        self.assertEqual((report["error"], report["requests"]), ("verification_required", 1))


def _png(colour: str = "navy") -> BytesIO:
    stream = BytesIO()
    Image.new("RGB", (512, 280), colour).save(stream, "PNG")
    stream.status = 200
    stream.headers = {"Content-Length": str(stream.tell())}
    stream.seek(0)
    return stream


@unittest.skipUnless(os.getenv("WEIXINMP_TEST_DATABASE") == "1", "isolated database only")
class StoreTests(unittest.TestCase):
    def test_raw_put_interrupted_before_and_after_storage(self):
        for received in (False, True):
            with self.subTest(received=received):
                sid, payload = links.StoreTest().fixture()
                raw = page(account_id=payload["accountId"])
                real = object_store.client()
                proxy = Mock(wraps=real)

                def lost(**kwargs):
                    if received:
                        real.put_object(**kwargs)
                    raise OSError("lost response")

                proxy.put_object.side_effect = lost
                args = repair.options(
                    ["--source-id", sid, "--url", URL, "--apply", "--attempts", "1"]
                )
                with (
                    patch.object(object_store, "client", return_value=proxy),
                    patch.object(repair, "request_page", return_value=raw),
                ):
                    result = repair.process(store.url_target(sid, URL), args)
                self.assertEqual(result["phase"], "raw", result)
                self.assertEqual(result["error"], "wechat_archive_incomplete")
                cid = result["content_id"]
                row = store.targets([cid], None, None, None, 1, None, True)[0]
                self.assertEqual(row["raw_status"], "pending" if received else "reference")
                http = Mock()
                http.open.side_effect = lambda *a, **kw: _png()
                args = repair.options(
                    ["--content-id", cid, "--apply", *(["--reparse"] if received else [])]
                )
                with (
                    patch.object(
                        repair, "request_page", return_value=raw.replace("<head>", "<head> ")
                    ) as get,
                    patch("app.media_archive.build_opener", return_value=http),
                    patch.object(real, "put_object", wraps=real.put_object) as put,
                    patch.object(object_store, "client", return_value=real),
                ):
                    result = repair.process(row, args)
                self.assertNotIn("error", result, result)
                self.assertEqual((result["new_versions"], result["version"]), (0, 1))
                self.assertEqual(get.call_count, 0 if received else 1)
                raw_puts = [call for call in put.call_args_list if "/raw-" in call.kwargs["Key"]]
                self.assertEqual(len(raw_puts), 0 if received else 1)
                self.assertFalse(store.targets([cid], None, None, None, 1, None, True))
                current = store.url_target(sid, URL)
                self.assertEqual(str(row["raw_id"]), str(current["raw_id"]))
                self.assertTrue(current["object_key"].endswith(f"raw-{current['sha256']}.json"))
                self.assertEqual(
                    store.saved_response(current, URL)[0],
                    raw if received else raw.replace("<head>", "<head> "),
                )
                with database() as cur:
                    cur.execute(
                        "SELECT count(*) n FROM data.content_objects WHERE content_id=%s AND kind='raw'",
                        (cid,),
                    )
                    self.assertEqual(cur.fetchone()["n"], 1)

    def test_parser_failure_recovers_from_a_separate_verified_snapshot(self):
        sid, payload = links.StoreTest().fixture()
        legacy = dict(
            item(),
            collector_account_id=payload["accountId"],
            public_text="前文\n后文",
            assets=[],
            published_at=datetime.fromtimestamp(1796801700, UTC).isoformat(),
            published_precision="minute",
            detail_error="verification_required",
        )
        state = dict(
            account=links.ACCOUNT, articles={"OfflineTest": dict(observations={"weixinmp": legacy})}
        )
        self.assertFalse(
            history.persist(state, False, source_id=sid, reading_repair=True)["failures"]
        )
        row = store.url_target(sid, URL)
        cid = str(row["id"])
        self.assertEqual((row["version"], row["issue"]), (1, "verification_required"))
        original = row["object_key"]
        with database() as cur:
            bind(cur, sid, "ABC:32:1", cid)
        row = store.url_target(sid, links.LONG)
        self.assertEqual(str(row["id"]), cid)
        self.assertEqual(row["source_url"], URL)
        args = repair.options(["--source-id", sid, "--url", links.LONG, "--apply"])
        with patch.object(repair, "request_page", side_effect=AssertionError):
            paused = repair.process(row, args)
        self.assertEqual((paused["source"], paused["requests"]), ("checkpoint", 0))
        # A non-interactive retry of the URL must now be explicit, even via a known alias.
        args = repair.options(["--source-id", sid, "--url", links.LONG, "--apply", "--refresh"])
        with (
            patch.object(
                repair,
                "request_page",
                return_value=page(account_id=payload["accountId"], url=links.LONG),
            ),
            patch.object(
                repair, "structure_page", side_effect=ValueError("article_media_unresolved")
            ),
        ):
            result = repair.process(row, args)
        self.assertEqual(result["error"], "article_media_unresolved", result)
        self.assertTrue(result["has_html"], result)
        with database() as cur:
            cur.execute("SELECT raw_object_key,version FROM data.contents WHERE id=%s", (cid,))
            self.assertEqual(dict(cur.fetchone()), dict(raw_object_key=original, version=1))
        row = store.targets([cid], None, None, None, 1, None, True)[0]
        self.assertNotEqual(row["object_key"], original)
        self.assertEqual(row["issue"], "article_media_unresolved")
        http = Mock()
        http.open.side_effect = lambda *a, **kw: _png()
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", return_value=http),
        ):
            result = repair.process(
                row, repair.options(["--content-id", cid, "--apply", "--reparse"])
            )
        self.assertNotIn("error", result, result)
        self.assertEqual((result["requests"], result["version"], result["new_versions"]), (0, 2, 1))
        self.assertFalse(store.targets([cid], None, None, None, 1, None, True))
        with self.assertRaisesRegex(ValueError, "article_version_changed"):
            store.media_jobs({**row, "assets": [{"role": "image"}]})
        with database() as cur:
            cur.execute(
                "SELECT version,reading_repair FROM data.content_versions WHERE content_id=%s ORDER BY version",
                (cid,),
            )
            self.assertEqual(
                [(v["version"], v["reading_repair"]) for v in cur.fetchall()],
                [(1, True), (2, True)],
            )
            cur.execute("SELECT 1 FROM data.content_processing_runs WHERE content_id=%s", (cid,))
            self.assertIsNone(cur.fetchone())
            cur.execute("SELECT 1 FROM data.speech_jobs WHERE content_id=%s", (cid,))
            self.assertIsNone(cur.fetchone())

    def test_absent_file_must_not_be_replaced_by_new_bytes_at_same_url(self):
        sid, payload = links.StoreTest().fixture()
        http = Mock()
        http.open.side_effect = lambda *a, **kw: _png()
        with (
            patch.object(
                repair, "request_page", return_value=page(account_id=payload["accountId"])
            ),
            patch("app.media_archive.build_opener", return_value=http),
        ):
            result = repair.process(
                store.url_target(sid, URL),
                repair.options(["--source-id", sid, "--url", URL, "--apply"]),
            )
        self.assertNotIn("error", result, result)
        cid = result["content_id"]
        row = store.url_target(sid, URL)
        args = repair.options(["--content-id", cid, "--apply", "--media-only", "--verify-files"])
        real = object_store.client()
        proxy = Mock(wraps=real)

        def head(**params):
            if "/image-" in params["Key"]:
                raise ClientError(
                    {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
                    "HeadObject",
                )
            return real.head_object(**params)

        proxy.head_object.side_effect = head
        http.open.side_effect = lambda *a, **kw: _png("red")
        with (
            patch.object(object_store, "client", return_value=proxy),
            patch("app.media_archive.build_opener", return_value=http),
            patch.object(repair, "request_page", side_effect=AssertionError),
        ):
            result = repair.process(row, args)
        self.assertEqual(result["failed"], {"archived_media_digest_changed": 1}, result)
        self.assertEqual((result["missing"], result["transfers"]), (1, 1))
        proxy.upload_file.assert_not_called()
        self.assertTrue(store.targets([cid], None, None, None, 1, None, True))
        # The real file comes back with its original hash. No replacement is needed.
        with patch("app.media_archive.build_opener", side_effect=AssertionError):
            result = repair.process(store.url_target(sid, URL), args)
        self.assertNotIn("error", result, result)
        self.assertFalse(store.targets([cid], None, None, None, 1, None, True))

    def test_archive_retry_reparse_and_no_new_ai(self):
        sid, payload = links.StoreTest().fixture()
        row = store.url_target(sid, URL)
        args = repair.options(
            ["--source-id", sid, "--url", URL, "--apply", "--workers", "1", "--attempts", "1"]
        )
        http = Mock()
        http.open.side_effect = [OSError("offline"), _png()]
        with (
            patch.object(
                repair, "request_page", return_value=page(account_id=payload["accountId"])
            ),
            patch("app.media_archive.build_opener", return_value=http),
        ):
            result = repair.process(row, args)
        self.assertEqual(result.get("error"), "wechat_archive_incomplete", result)
        cid = result["content_id"]
        self.assertTrue(cid)
        row = store.targets([cid], None, None, None, 1, None, True)[0]
        self.assertEqual(row["issue"], "wechat_archive_incomplete")
        self.assertEqual(row["version"], 1)
        with database() as cur:
            cur.execute(
                """SELECT status,presentation->>'archive_error' AS error FROM data.content_objects
                           WHERE content_id=%s AND presentation ? 'archive_error'""",
                (cid,),
            )
            self.assertEqual(dict(cur.fetchone()), dict(status="reference", error="OSError"))
        args = repair.options(["--content-id", cid, "--apply", "--media-only", "--verify-files"])
        http.open.side_effect = [_png()]
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", return_value=http),
        ):
            media = repair.process(row, args)
            self.assertNotIn("error", media, media)
            self.assertEqual(media["transfers"], 1)
            args = repair.options(["--content-id", cid, "--apply", "--reparse", "--verify-files"])
            replay = repair.process(store.targets([cid], None, None, None, 1, None, False)[0], args)
        self.assertNotIn("error", replay, replay)
        self.assertEqual(
            (replay["new_versions"], replay["transfers"], replay["requests"]), (0, 0, 0)
        )
        self.assertFalse(store.targets([cid], None, None, None, 1, None, True))
        with database() as cur:
            cur.execute(
                """SELECT count(*) AS n,bool_and(status='ready') AS ready
                           FROM data.content_objects WHERE content_id=%s""",
                (cid,),
            )
            self.assertEqual(dict(cur.fetchone()), dict(n=3, ready=True))
            cur.execute("SELECT 1 FROM data.content_processing_runs WHERE content_id=%s", (cid,))
            self.assertFalse(cur.fetchone())
            cur.execute("SELECT 1 FROM data.speech_jobs WHERE content_id=%s", (cid,))
            self.assertFalse(cur.fetchone())
            cur.execute(
                """SELECT 1 FROM data.source_sync_states st JOIN data.collection_configs cfg
                           ON cfg.id=st.config_id WHERE cfg.source_id=%s AND st.last_success_at IS NOT NULL""",
                (sid,),
            )
            self.assertFalse(cur.fetchone())
