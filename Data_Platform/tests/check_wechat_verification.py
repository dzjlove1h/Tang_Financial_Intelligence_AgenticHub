"""Exercise Verify's actual response parser with controlled HTTP responses."""

import unittest
from http.client import IncompleteRead
from unittest.mock import patch

from app.wechat_verification import MAX_PAGE_BYTES, check_article

URL = "https://mp.weixin.qq.com/s/Only_Public-1"


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.connection = self.enterContext(patch("app.wechat_verification.HTTPSConnection"))
        self.client = self.connection.return_value
        self.response = self.client.getresponse.return_value.__enter__.return_value
        self.response.status = 200
        self.response.getheader.return_value = None

    def test_readable_and_title_mismatch_never_return_the_body(self):
        self.response.read.return_value = (
            '<h1 id="activity-name">财 经</h1><div id="js_content">'
            "<p>正文</p><script>hidden</script><div>信息</div></div>"
        ).encode()
        result = check_article(URL + "?scene=1#ignored", "财经")
        self.connection.assert_called_once_with("mp.weixin.qq.com", timeout=12)
        self.assertEqual(self.client.request.call_args.args, ("GET", "/s/Only_Public-1"))
        self.response.read.assert_called_once_with(MAX_PAGE_BYTES + 1)
        self.assertEqual(
            result,
            {"status": "readable", "title_matches": True, "body_chars": 5, "http_status": 200},
        )
        mismatch = check_article(URL, "另一篇")
        self.assertEqual(mismatch["status"], "title_mismatch")
        self.assertFalse(mismatch["title_matches"])

    def test_invalid_url_is_not_requested(self):
        for bad in (
            None,
            "http://mp.weixin.qq.com/s/id",
            URL + "/invalid",
            "https://mp.weixin.qq.com.evil.example/s/test",
            "https://mp.weixin.qq.com@example.org/s/test",
            "https://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=1",
        ):
            self.assertEqual(check_article(bad, "title"), {"status": "invalid_url"})
        self.connection.assert_not_called()

    def test_redirects_errors_and_limits(self):
        for code, location, expected in (
            (302, "https://example.org/captcha/verify", "verification_required"),
            (301, "https://example.org/other", "redirect"),
            (503, None, "http_error"),
        ):
            self.response.status = code
            self.response.getheader.return_value = location
            self.assertEqual(check_article(URL, "title")["status"], expected)
        self.response.read.assert_not_called()
        self.assertEqual(self.client.request.call_count, 3)
        self.response.status = 200
        self.response.read.return_value = b"x" * (MAX_PAGE_BYTES + 1)
        self.assertEqual(check_article(URL, "title")["status"], "response_too_large")
        for error in (TimeoutError(), IncompleteRead(b"")):
            self.response.read.side_effect = error
            self.assertEqual(check_article(URL, "title")["status"], "request_failed")

    def test_image_only_and_incomplete_body_are_not_reported_as_readable(self):
        for body in ('<img src="ignored"/></div>', "<p>partial</p>"):
            self.response.read.return_value = (
                '<h1 id="activity-name">Title</h1><div id="js_content">' + body
            ).encode()
            result = check_article(URL, "Title")
            self.assertEqual(result["status"], "no_article")
            self.assertEqual(result["body_chars"], 0)


if __name__ == "__main__":
    unittest.main()
