"""Media regression checks using article-scoped RSS and archive observations."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from botocore.exceptions import ClientError

from scripts.archive_wechat_media import BUCKET, digest, process_media
from scripts.collect_wechat_history import main
from scripts.persist_wechat_history import _stage_article
from scripts.wechat_articles import rss_articles
from scripts.wechat_media import article_media, downloadable


class WechatMediaTests(unittest.TestCase):
    def test_publication_precision_can_improve_independently_of_body(self):
        from scripts.weixinmp_adapter import observation

        source = {"display_name": "A", "id": "source", "config_id": "config", "run_id": "run"}
        export = {
            "account": "A",
            "accountId": "gh_a",
            "title": "post",
            "url": "https://mp.weixin.qq.com/s/post",
            "publishedAt": "2026-12-09",
            "text": "此前采集的完整正文",
        }
        day = observation(export, "A", None)
        shorter = observation(
            {**export, "publishedAt": "2026年12月9日 12:09", "text": "短文"}, "A", None
        )
        cur = Mock()
        content = {"id": "content", "version": 1}
        with (
            patch("scripts.persist_wechat_history.import_manual"),
            patch("scripts.persist_wechat_history.save_detail") as saved,
        ):
            cur.fetchone.side_effect = [None, content]
            _stage_article(cur, source, "post", {"weixinmp": day})
            previous = {
                "payload": saved.call_args.args[1]["payload"],
                "media": [],
                "published_precision": "day",
                "body_erased_at": None,
                "status": "active",
                "version": 1,
            }
            cur.fetchone.side_effect = [previous, {**content, "version": 2}]
            _, changed = _stage_article(cur, source, "post", {"weixinmp": shorter})
            self.assertTrue(changed)
            corrected = saved.call_args.args[1]["payload"]
            self.assertEqual(corrected["body_text"], export["text"])
            self.assertEqual(corrected["published_at"], "2026-12-09T04:09:00Z")
            self.assertEqual(saved.call_args.kwargs["metadata"]["published_precision"], "minute")

            cur.fetchone.side_effect = [
                {**previous, "payload": corrected, "published_precision": "minute", "version": 2},
                {**content, "version": 2},
            ]
            _, changed = _stage_article(cur, source, "post", {"weixinmp": day})
            self.assertFalse(changed)
            self.assertEqual(saved.call_count, 2)

    def test_media_change_gets_a_new_version_and_replay_reuses_it(self):
        row = rss_articles(
            "<rss><channel><title>A</title><item><title>post</title><link>https://mp.weixin.qq.com/s/post</link>"
            '<enclosure type="image/png" url="https://mmbiz.qpic.cn/image"/></item></channel></rss>',
            "A",
        )[0]
        source = {"display_name": "A", "id": "source", "config_id": "config", "run_id": "run"}
        cur = Mock()
        content = {"id": "content", "version": 1}
        cur.fetchone.side_effect = [None, content]
        with (
            patch("scripts.persist_wechat_history.import_manual") as imported,
            patch("scripts.persist_wechat_history.save_detail") as saved,
        ):
            jobs, changed = _stage_article(cur, source, "post", {"rss": row})
            self.assertTrue(changed)
            payload = imported.call_args.args[1].model_dump(mode="json")
            self.assertEqual(saved.call_args.kwargs["metadata"]["wechat_media"], row["assets"])
            prior = {
                **content,
                "payload": payload,
                "media": row["assets"],
                "body_erased_at": None,
                "status": "active",
            }
            cur.fetchone.side_effect = [prior, content]
            again, changed = _stage_article(cur, source, "post", {"rss": row})
            self.assertFalse(changed)
            self.assertEqual(jobs, again)
            self.assertEqual(imported.call_count, 1)
            cur.fetchone.side_effect = [prior, content]
            legacy = {k: v for k, v in row.items() if k not in {"assets", "media_version"}}
            legacy_jobs, changed = _stage_article(cur, source, "post", {"rss": legacy})
            self.assertFalse(changed)
            self.assertEqual([job.asset for job in legacy_jobs], [job.asset for job in jobs])
            self.assertEqual(imported.call_count, 1)
            cur.fetchone.side_effect = [prior, {**content, "version": 2}]
            _, changed = _stage_article(cur, source, "post", {"rss": {**row, "assets": []}})
            self.assertTrue(changed)
            self.assertEqual(saved.call_args.kwargs["metadata"]["wechat_media"], [])
        with self.assertRaisesRegex(ValueError, "article_identity_mismatch"):
            _stage_article(cur, source, "other", {"rss": row})

    def test_mp4_roundtrip_and_player_reference_are_separate(self):
        from io import BytesIO

        payload = b"\x00\x00\x00\x18ftypisom" + b"test-media"
        response = BytesIO(payload)
        response.status = 200
        response.headers = {"Content-Length": str(len(payload))}
        s3 = MagicMock()
        s3.head_object.side_effect = ClientError(
            {"ResponseMetadata": {"HTTPStatusCode": 404}, "Error": {"Code": "NoSuchKey"}},
            "HeadObject",
        )
        s3.get_object.return_value["Body"].iter_chunks.return_value = [payload]
        article = rss_articles(
            """<rss><channel><title>A</title><item><title>One</title>
            <link>https://mp.weixin.qq.com/s/first</link>
            <description><![CDATA[<iframe src="https://v.qq.com/iframe?vid=abc"></iframe>]]></description>
            <enclosure type="video/mp4" url="https://mpvideo.qpic.cn/clip.mp4"/>
            </item></channel></rss>""",
            "A",
        )[0]
        state = {"account": "A", "articles": {"first": {"observations": {"rss": article}}}}
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("app.object_store.client", return_value=s3),
            patch("app.media_archive.build_opener") as opener,
        ):
            opener.return_value.open.return_value = response
            folder = Path(tmp)
            result = process_media(folder, state, False)
            receipt = json.loads(
                (folder / "media" / digest("A")[:24] / (digest("first") + ".json")).read_text()
            )
        self.assertEqual(result["verified_files"], 1)
        self.assertEqual(receipt["bucket"], BUCKET)
        self.assertEqual(receipt["objects"][0]["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(receipt["references"][0]["role"], "player")

    def test_images_clips_and_posters_remain_distinct(self):
        image = "https://mmbiz.qpic.cn/img/640?wx_fmt=png"
        proxy = "https://wechat2rss.bestblogs.dev/img-proxy/?u=https%3A%2F%2Fmmbiz.qpic.cn%2Fimg%2F640%3Fwx_fmt%3Dpng"
        body = f"""<img data-src="{image}#imgIndex=1"><img src="{proxy}">
        <video poster="https://mmbiz.qpic.cn/poster"><source src="https://mpvideo.qpic.cn/movie.mp4"></video>
        <mp-common-videosnap data-type="live" data-noticeid="notice-1"></mp-common-videosnap>
        <iframe src="https://v.qq.com/txp/iframe/player.html?vid=clip"></iframe>"""
        rows = article_media(body, "", [])
        self.assertCountEqual(
            [r["role"] for r in rows], ["image", "poster", "video", "live_notice", "player"]
        )
        self.assertEqual(next(r["url"] for r in rows if r["role"] == "image"), image)
        self.assertCountEqual(
            [r["role"] for r in rows if r["downloadable"]], ["image", "video", "poster"]
        )
        self.assertFalse(downloadable("https://mpvideo.qpic.cn.invalid/1.mp4", "video"))
        self.assertFalse(downloadable("https://mpvideo.qpic.cn/list.m3u8", "video"))

    def test_replay_uses_local_observations_without_fetching_old_index(self):
        article = rss_articles(
            "<rss><channel><title>A</title><item><title>One</title>"
            "<link>https://mp.weixin.qq.com/s/first</link></item></channel></rss>",
            "A",
        )[0]
        article.pop("assets")
        article.pop("media_version")
        article["index_url"] = "https://example.org/retired-feed"
        state = {"account": "A", "articles": {"first": {"observations": {"rss": article}}}}
        with (
            tempfile.TemporaryDirectory() as folder,
            patch(
                "sys.argv",
                ["collect_wechat_history", "--media-only", "--references-only", "--output", folder],
            ),
            patch("scripts.collect_wechat_history.followed_accounts", return_value=["A"]),
            patch(
                "scripts.collect_wechat_history.persist", return_value={"ready": {}, "failures": []}
            ) as persist,
            patch(
                "scripts.x_public_io.PublicIndex.fetch",
                side_effect=AssertionError("network access"),
            ),
        ):
            checkpoint = Path(folder) / (digest("A")[:24] + ".json")
            checkpoint.write_text(json.dumps(state), encoding="utf-8")
            main()
            self.assertEqual(json.loads(checkpoint.read_text(encoding="utf-8")), state)
            persist.assert_called_once_with(state, True, None, retry_missing=False)
