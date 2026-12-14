"""Recompute the 026 X video comparison offline. No media, network, DB or API key needed."""

import json
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from statistics import mean
from unittest import TestCase

EVIDENCE = Path(__file__).parents[1] / "docs" / "026-X完整有声视频计量.json"


class FullVideoComparison(TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(EVIDENCE.read_text(encoding="utf-8"), parse_float=Decimal)

    def test_original_and_one_manual_call(self) -> None:
        source = self.data["source"]
        self.assertEqual((source["mp4_bytes"], source["duration_ms"]), (21708128, 139738))
        self.assertTrue(source["inline_decoded_sha256_equal"])
        self.assertEqual((source["audio_codec"], source["channels"]), ("aac", 2))
        call = self.data["manual_request"]
        self.assertEqual(
            (call["model"], call["http"], call["finish"]), ("glm-5.3-flash", 200, "stop")
        )
        self.assertEqual((call["calls"], call["other_model_calls"], call["retries"]), (1, 0, 0))

    def test_metering(self) -> None:
        r = self.data["manual_request"]
        rates = r["cny_per_million"]
        self.assertEqual(r["input"] + r["output"], r["total"])
        self.assertTrue(0 <= r["cached"] <= r["input"])
        self.assertTrue(0 <= r["reasoning_in_output"] <= r["output"] <= r["max_tokens"])
        cny = (
            (r["input"] - r["cached"]) * rates["input"]
            + r["cached"] * rates["cached"]
            + r["output"] * rates["output"]
        ) / 1_000_000
        self.assertEqual(cny, Decimal("0.1421444"))
        self.assertEqual(
            cny.quantize(Decimal("0.000001"), rounding=ROUND_CEILING), r["estimate_cny"]
        )
        local = self.data["paraformer"]
        self.assertEqual(local["asr_ms"] + local["probe_ms"], local["total_ms"])
        self.assertLessEqual(
            abs(sum(w["elapsed_ms"] for w in local["windows"]) - local["asr_ms"]), 3
        )
        self.assertEqual(round(r["elapsed_ms"] / local["asr_ms"], 2), 3.02)

    def test_full_decode_and_no_speech_score(self) -> None:
        local, audio = self.data["paraformer"], self.data["audio"]
        self.assertTrue(local["control"]["nonblank"])
        cursor = 0
        for window in local["windows"]:
            start, end = window["span"]
            self.assertEqual(start, cursor)
            self.assertTrue(0 < end - start <= 30000)
            self.assertLessEqual(abs(end - start - window["decoded_ms"]), 1)
            self.assertEqual(window["status"], "unrecognized")
            cursor = end
        self.assertEqual(cursor, self.data["source"]["duration_ms"])
        self.assertEqual((audio["glm_access"], audio["glm_nonempty"]), ("unavailable", 0))
        self.assertFalse(audio["glm_tail_reported"])
        self.assertEqual(len(audio["windows_ms"]), 6)
        self.assertEqual(audio["glm_matches"], [False] * 6)
        self.assertEqual(local["matches"], [False] * 6)
        self.assertIsNone(audio["wer"])
        tail_start, tail_end = audio["windows_ms"][-1]
        self.assertTrue(self.data["vision"]["black_start_ms"] < tail_start < tail_end)
        self.assertTrue(tail_end < audio["tail_quiet_start_ms"] < cursor)
        self.assertEqual(
            audio["tail_quiet_start_ms"] - self.data["vision"]["black_start_ms"], 18782
        )

    def test_scene_times_and_visible_text(self) -> None:
        v = self.data["vision"]
        delta = [abs(x - y) for x, y in zip(v["reference_ms"], v["glm_ms"], strict=True)]
        self.assertEqual((v["scene_count"], v["matched_scene_count"]), (9, 9))
        self.assertEqual((len(delta), mean(delta), max(delta)), (8, 275.125, 1000))
        self.assertEqual(sum(d <= 500 for d in delta), 7)
        self.assertEqual(v["reference_ms"][-1], v["black_start_ms"])
        self.assertEqual(self.data["source"]["duration_ms"] - v["glm_end_ms"], 738)
        labels = list(zip(v["label_times_ms"], v["label_exact"], strict=True))
        self.assertEqual((len(labels), sum(v["label_exact"])), (5, 4))
        self.assertEqual([t for t, exact in labels if not exact], [28000])
        self.assertEqual(self.data["source"]["subtitle_tracks"], 0)
        self.assertEqual((v["dialogue_caption_reference"], v["glm_caption_count"]), (0, 0))
        self.assertIsNone(v["caption_accuracy"])

    def test_no_business_changes(self) -> None:
        a = self.data["audit"]
        self.assertEqual((a["groups"], a["counts_and_fingerprints_unchanged"]), (14, 14))
        self.assertEqual(a["summary_before"], a["summary_after"])
        self.assertEqual(a["auto_enqueue"], ["D", "D"])
        self.assertEqual(a["hourly_quota_delta"], 1)
