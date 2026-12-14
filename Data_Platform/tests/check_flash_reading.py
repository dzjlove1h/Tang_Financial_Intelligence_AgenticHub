"""Offline checks for 015.4. No browser, database or credentials required."""

import unittest
from datetime import UTC, datetime

from app.flash.models import Entry, normalize
from app.flash.reading import FlashReading

OBSERVED = datetime(2026, 12, 13, 16, 0, 4, tzinfo=UTC)
CLS_LINK = "https://www.cls.cn/detail/123"
JIN10_LINK = "https://flash.jin10.com/detail/example-123.html"


def _entry(**changes):
    return Entry.model_validate(
        {"clock": "23:59:58", "body": "演示快讯正文", "important_hint": True, **changes}
    )


class ReadingTests(unittest.TestCase):
    def test_only_the_five_fields(self):
        news = normalize("cls", _entry(title="示例", body="【示例】正文", link=CLS_LINK), OBSERVED)
        news.update(id="internal", version=3, debug="private")
        self.assertEqual(
            FlashReading.from_news(news).model_dump(mode="json"),
            {
                "published_at": "2026-12-13T15:59:58Z",
                "body": "【示例】正文",
                "link": CLS_LINK,
                "important": True,
                "platform": "cls",
            },
        )

    def test_nullable_link_and_separate_title(self):
        news = normalize("jin10", _entry(important_hint=False, title="单列标题"), OBSERVED)
        data = FlashReading.from_news(news).model_dump(mode="json")
        self.assertIsNone(data["link"])
        self.assertIs(data["important"], False)
        self.assertEqual(data["body"], "演示快讯正文")
        self.assertEqual(FlashReading.model_validate(data).model_dump(mode="json"), data)
        with self.assertRaises(ValueError):
            FlashReading.model_validate({**data, "title": "单列标题"})

    def test_time_and_importance_follow_source_fields(self):
        row = _entry(clock="00:00:02", published_at="2026-12-11T00:00:02+08:00")
        news = normalize("jin10", row, OBSERVED)
        news.update(first_received_at=OBSERVED.isoformat(), body="普通文字")
        reading = FlashReading.from_news(news)
        self.assertEqual(reading.model_dump(mode="json")["published_at"], "2026-12-10T16:00:02Z")
        self.assertIs(reading.important, True)
        news.update(published_at="2026-12-14T00:00:02+08:00", body="重要", important=False)
        reading = FlashReading.from_news(news)
        self.assertEqual(reading.model_dump(mode="json")["published_at"], "2026-12-13T16:00:02Z")
        self.assertIs(reading.important, False)

    def test_wrong_source_or_untrusted_url(self):
        for platform, good, other in (
            ("cls", CLS_LINK, JIN10_LINK),
            ("jin10", JIN10_LINK, CLS_LINK),
        ):
            news = normalize(platform, _entry(link=good), OBSERVED)
            self.assertEqual(FlashReading.from_news(news).link, good)
            for bad in (
                "",
                other,
                "https://www.jin10.com/",
                good + "?q=1",
                good + "#x",
                "javascript:void(0)",
            ):
                with self.subTest(platform=platform, link=bad), self.assertRaises(ValueError):
                    FlashReading.from_news({**news, "link": bad})

    def test_no_defaults_for_missing_or_invalid_fields(self):
        news = normalize("jin10", _entry(), OBSERVED)
        for field in (*FlashReading.model_fields, "status"):
            with self.subTest(missing=field), self.assertRaises(ValueError):
                FlashReading.from_news({k: v for k, v in news.items() if k != field})
        for key, values in {
            "important": ("false", 1, None),
            "body": ("", "  ", "\x00", "文" * 16001),
            "platform": ("unknown", None),
            "published_at": (12345, "2026-12-14T11:11:11", "bad-time"),
            "status": ("unknown",),
        }.items():
            for v in values:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    FlashReading.from_news({**news, key: v})

    def test_identity_and_change_boundaries(self):
        original = normalize("jin10", _entry(), OBSERVED)
        other = normalize("jin10", _entry(body="同秒的另一条消息"), OBSERVED)
        self.assertEqual(original["published_at"], other["published_at"])
        self.assertNotEqual(original["message_key"], other["message_key"])
        self.assertEqual(
            original["message_key"], normalize("jin10", _entry(), OBSERVED)["message_key"]
        )
        linked = normalize("jin10", _entry(link=JIN10_LINK), OBSERVED)
        # A late permalink must not be re-ingested as a second new item.
        self.assertNotEqual(original["message_key"], linked["message_key"])
        updated = normalize("jin10", _entry(link=JIN10_LINK, important_hint=False), OBSERVED)
        self.assertEqual(updated["message_key"], linked["message_key"])
        self.assertIs(FlashReading.from_news(updated).important, False)
        self.assertIsNone(FlashReading.from_news({**updated, "status": "withdrawn"}))
