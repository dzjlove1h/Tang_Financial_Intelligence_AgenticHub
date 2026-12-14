"""C5: overlapping claims must not consume incompatible financial literals."""

from unittest import TestCase

from app.video_timeline import align


def event(text, kind="speech", start=100, end=3000, quality="candidate"):
    return {
        "start_ms": start,
        "end_ms": end,
        "quality": quality,
        "kind": kind,
        "text": text,
        "ref": f"{start}-{kind}-{text}",
    }


class TimelineCheck(TestCase):
    def test_three_sources_form_one_traceable_group(self):
        rows = [
            event("净利润 3.6 亿元。"),
            event("净利润3.6亿元", "subtitle", 50, 1700),
            event("净利润3.6亿元", "burned_caption_candidate", 1100, 1100, "uncertain"),
        ]
        (merged,) = align(rows, 10000)
        self.assertEqual(merged["quality"], "uncertain")
        self.assertEqual((merged["start_ms"], merged["end_ms"]), (50, 3000))
        self.assertCountEqual([e["ref"] for e in merged["sources"]], [e["ref"] for e in rows])
        self.assertEqual(align(rows[::-1], 10000), [merged])

    def test_sign_currency_time_and_forecast_conflicts_are_preserved(self):
        for a, b in [
            ("同比+3%", "同比-3%"),
            ("营收10美元", "营收10港元"),
            ("2025净利3亿", "2026净利3亿"),
            ("预计营收3亿", "实际营收3亿"),
            ("EPS 1.30", "EPS 1.03"),
            ("价格12.3", "价格123"),
        ]:
            with self.subTest(a=a, b=b):
                first, second = align([event(a), event(b, "screen_text")], 4000)
                self.assertEqual(first["possible_conflicts"], [second["id"]])
                self.assertEqual(second["possible_conflicts"], [first["id"]])

    def test_same_number_different_entities_and_distinct_times(self):
        rows = [
            event("甲公司营收3亿"),
            event("乙公司营收3亿", "subtitle"),
            event("甲公司营收3亿", "screen_text", 5100, 5100),
            event(""),
        ]
        groups = align(rows, 10000)
        self.assertEqual(len(groups), 3)
        self.assertFalse(any(g["possible_conflicts"] for g in groups))

    def test_out_of_range_is_never_published(self):
        with self.assertRaisesRegex(ValueError, "invalid_evidence_time"):
            align([event("无效", start=-1)], 3000)
        with self.assertRaisesRegex(ValueError, "invalid_evidence_time"):
            align([event("越界")], 2000)
