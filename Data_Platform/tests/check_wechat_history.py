"""Verify WeChat identity and compatibility with historical observations."""

import json
import unittest
from unittest.mock import patch

from scripts.wechat_articles import archive_page, rss_articles
from scripts.x_public_io import PublicIndex

FEED = "https://example.org/wechat.xml"
LINK = "https://mp.weixin.qq.com/s?__biz=ABC&mid=42&idx=1"


class WechatHistoryTests(unittest.TestCase):
    def test_legacy_archive_uses_labeled_original_and_ignores_cited_posts(self):
        feed = "http://feedmaker.kindle4rss.com/feeds/example.weixin.xml"
        entry = {
            "published": 1000,
            "title": "Example",
            "origin": {"streamId": "feed/" + feed, "title": "A"},
            "alternate": [{"href": "https://weixin.sogou.com/weixin?query=example"}],
            "content": {
                "content": f'<a href="https://mp.weixin.qq.com/s/other">引用</a><a href="{LINK}">原文</a>'
            },
        }
        data = json.dumps({"id": "feed/" + feed, "items": [entry]})
        rows, _, _ = archive_page(data, "A", feed)
        self.assertEqual(rows[0]["article_id"], "ABC:42:1")

    def test_rss_keeps_body_separate_from_summary_and_verifies_channel(self):
        xml = """<rss><channel><title>A</title><item><title>Post</title>
        <link>https://mp.weixin.qq.com/s/token</link><description>Intro</description>
        </item></channel></rss>"""
        self.assertEqual(rss_articles(xml, "A")[0]["public_text"], "")
        with self.assertRaisesRegex(ValueError, "account_mismatch"):
            rss_articles(xml, "B")

    def test_different_feed_cannot_supply_articles(self):
        with self.assertRaisesRegex(ValueError, "archive_stream_mismatch"):
            archive_page(json.dumps({"id": "feed/" + FEED, "items": [{"origin": {}}]}), "A", FEED)

    def test_longest_robots_rule_for_public_stream(self):
        client = PublicIndex("https://example.org")
        with patch.object(
            client,
            "read",
            return_value="User-agent: *\nDisallow: /v3/\nAllow: /v3/streams/contents",
        ):
            client.request_interval("https://example.org/v3/streams/contents?count=3")
            with self.assertRaisesRegex(ValueError, "robots_disallowed"):
                client.request_interval("https://example.org/v3/private")
