"""Focused checks for link resolution, scoping and media extraction."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.wechat_article_detail import fetch_detail, parse_article
from scripts.weixinmp_adapter import observation
from scripts.weixinmp_batch import run
from tests.check_weixinmp import ACCOUNT, PAYLOAD

HTML = f"""
<meta property="og:image" content="https://mmbiz.qpic.cn/cover">
<a id="js_name">{ACCOUNT}</a>
<div id="js_content">
  <div><p>原文 &amp; 例子</p><img data-src="https://mmbiz.qpic.cn/inside" /></div>
  <video poster="https://mmbiz.qpic.cn/poster"><source src="https://mpvideo.qpic.cn/video.mp4"></video>
  <iframe src="https://v.qq.com/iframe/player.html?vid=test"></iframe>
</div>
<img src="https://mmbiz.qpic.cn/unrelated">
"""


class LinkDetailTest(unittest.TestCase):
    def test_scoped_media_and_body(self):
        body, media = parse_article(HTML, ACCOUNT)
        self.assertEqual(body, "原文 & 例子")
        self.assertEqual(
            {item["role"] for item in media}, {"image", "cover", "poster", "video", "player"}
        )
        self.assertFalse(any(item["url"].endswith("unrelated") for item in media))
        self.assertTrue(next(item for item in media if item["role"] == "video")["downloadable"])
        with self.assertRaisesRegex(ValueError, "article_publisher_mismatch"):
            parse_article(HTML, "其他公众号")

    def test_blocked_fetch_preserves_link_and_body(self):
        article = observation(PAYLOAD, ACCOUNT, None)
        with patch(
            "scripts.wechat_article_detail.INDEX.fetch", side_effect=ValueError("robots_disallowed")
        ):
            result = fetch_detail(article)
        self.assertEqual(result["article_url"], article["article_url"])
        self.assertEqual(result["public_text"], PAYLOAD["text"])
        self.assertEqual(result["detail_error"], "robots_disallowed")

    def test_matching_feed_can_complete_blocked_article(self):
        article = observation(PAYLOAD, ACCOUNT, None)
        matched = {**article, "public_text": "已核对正文", "assets": [{"role": "video"}]}
        with (
            patch(
                "scripts.wechat_article_detail.INDEX.fetch",
                side_effect=ValueError("robots_disallowed"),
            ),
            patch("scripts.wechat_article_detail._feed_detail", return_value=matched),
        ):
            result = fetch_detail(article)
        self.assertEqual(result["detail_source"], "matched_rss")
        self.assertEqual(result["article_url"], article["article_url"])
        self.assertEqual(result["assets"], matched["assets"])

    def test_batch_keeps_discovered_link_when_detail_is_pending(self):
        source_id = "033dd381-7161-48ec-ad18-2969ab52e413"
        link = "https://mp.weixin.qq.com/s/TestEntry"
        expected = {"article_url": link, "failures": [], "detail_error": "robots_disallowed"}
        with (
            TemporaryDirectory() as path,
            patch("scripts.weixinmp_batch.followed_accounts", return_value={ACCOUNT: ACCOUNT}),
            patch(
                "scripts.weixinmp_batch._latest", return_value=json.dumps(PAYLOAD).encode()
            ) as latest,
            patch(
                "scripts.weixinmp_batch._pipeline",
                side_effect=[{ACCOUNT: source_id}, expected, {ACCOUNT: source_id}],
            ),
        ):
            folder = Path(path)
            self.assertEqual(run(folder, replay=False, discover_only=False), 1)
            latest.assert_called_once_with(ACCOUNT, "", no_mouse=False)
            report = json.loads((folder / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(report[ACCOUNT]["status"], "detail_pending")
            self.assertEqual(report[ACCOUNT]["article_url"], link)
            saved = next(folder.glob("????????????????????????.json")).read_text(encoding="utf-8")
            self.assertNotIn("text", json.loads(saved))
            self.assertEqual(run(folder, replay=False, discover_only=False), 1)
            self.assertEqual(latest.call_count, 1)

    def test_batch_stops_on_blocked_desktop(self):
        with (
            TemporaryDirectory() as path,
            patch(
                "scripts.weixinmp_batch.followed_accounts",
                return_value={ACCOUNT: ACCOUNT, "第二个账号": "第二个账号"},
            ),
            patch(
                "scripts.weixinmp_batch._latest",
                side_effect=RuntimeError("weixinmp_window_obstructed"),
            ) as latest,
        ):
            folder = Path(path)
            self.assertEqual(run(folder, replay=False, discover_only=True), 1)
            latest.assert_called_once_with(ACCOUNT, "", no_mouse=False)
            report = json.loads((folder / "collection.json").read_text(encoding="utf-8"))
            self.assertEqual(report[ACCOUNT]["error"], "weixinmp_window_obstructed")
            self.assertNotIn("第二个账号", report)
