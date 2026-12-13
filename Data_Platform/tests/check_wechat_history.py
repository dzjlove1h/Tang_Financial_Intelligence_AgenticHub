"""Verify WeChat identity and compatibility with historical observations."""

import json
import unittest
from unittest.mock import patch

from scripts.wechat_articles import archive_page, rss_articles
from scripts.wechat_reprints import reprint_article
from scripts.x_public_io import PublicIndex

FEED = "https://example.org/wechat.xml"
LINK = "https://mp.weixin.qq.com/s?__biz=ABC&mid=42&idx=1"


class WechatHistoryTests(unittest.TestCase):
    def test_legacy_rss_does_not_turn_title_into_body(self):
        xml = """<rss xmlns:c="http://purl.org/rss/1.0/modules/content/"><channel>
        <title>A | wechat-feeds</title><item><link>https://mp.weixin.qq.com/s/post</link>
        <title>Index title</title><c:encoded>Index title</c:encoded></item></channel></rss>"""
        self.assertEqual(rss_articles(xml, "A")[0]["public_text"], "")
        with self.assertRaisesRegex(ValueError, "account_mismatch"):
            rss_articles(xml, "AA")

    def test_reprint_requires_header_attribution_and_scopes_body(self):
        page = (
            '<h1>Report</h1>来源： <a href="https://mp.weixin.qq.com/s/post"> A 原文链接 </a>'
            '<div id="news-content"><div>story</div><p>paragraph</p></div><p>unrelated</p>'
        )
        url = "https://www.meltoday.com/content-123"
        row = reprint_article(page, url, "A")
        self.assertEqual(row["article_id"], "post")
        self.assertEqual(row["text_provenance"], "attributed_reprint")
        self.assertIsNone(row["published_at"])
        self.assertIn("paragraph", row["public_text"])
        self.assertNotIn("unrelated", row["public_text"])
        with self.assertRaisesRegex(ValueError, "account_mismatch"):
            reprint_article(page, url, "B")
        with self.assertRaisesRegex(ValueError, "missing_wechat_original"):
            reprint_article(page.replace("mp.weixin.qq.com", "example.com"), url, "A")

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
