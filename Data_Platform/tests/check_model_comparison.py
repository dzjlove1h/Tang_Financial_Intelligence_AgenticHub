"""Recompute 026 results from redacted measurements. Offline and independent of the API."""

import json
from decimal import Decimal
from pathlib import Path
from statistics import mean, median
from unittest import TestCase

MEASUREMENTS = Path(__file__).parents[1] / "docs" / "026-多模态模型对照计量.json"


class Comparison(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(MEASUREMENTS.read_text(encoding="utf-8"), parse_float=Decimal)

    def test_manual_calls_and_cost(self):
        calls = self.data["calls"]
        self.assertEqual(
            [(r["sample"], r["model"]) for r in calls],
            [("table", "deepseek-flash"), ("page9", "deepseek-flash"), ("gold", "glm-5.3-flash")],
        )
        costs = []
        for r in calls:
            prices = self.data["tariffs_cny_per_million"][r["model"]]
            self.assertEqual(r["finish"], "stop")
            self.assertEqual(r["total"], r["input"] + r["output"])
            self.assertTrue(0 <= r["hit"] <= r["input"])
            self.assertTrue(0 <= r["reasoning_in_output"] <= r["output"])
            units = (
                r["hit"] * prices["hit"]
                + (r["input"] - r["hit"]) * prices["miss"]
                + r["output"] * prices["out"]
            )
            costs.append(Decimal(units) / 1_000_000)
        self.assertEqual(sum(costs), Decimal("0.032326"))
        self.assertEqual(sum(r["total"] for r in calls), 26581)
        print("CNY estimates", *[str(v) for v in costs], "total", sum(costs))

    def test_image_denominators(self):
        table = self.data["table"]
        page = self.data["page9"]
        self.assertEqual([median(a["local_ms"]) for a in (table, page)], [1191, 1466])
        for k, expected in [("local", (4, 57, 7)), ("flash", (6, 60, 10))]:
            header, *rows = table[k + "_correct_by_row"]
            self.assertEqual(len(rows) * table["columns"], 60)
            self.assertTrue(all(0 <= n <= table["columns"] for n in [header, *rows]))
            self.assertEqual((header, sum(rows), rows.count(table["columns"])), expected)
        self.assertEqual([sum(page[k + "_expressions"]) for k in ("local", "flash")], [0, 2])
        self.assertEqual(
            [round(100 * page[k + "_edits"] / page["characters"], 2) for k in ("local", "flash")],
            [3.36, 0.0],
        )

    def test_unavailable_audio_has_no_transcript_score(self):
        video = self.data["gold"]
        self.assertEqual(video["glm_audio"], "unavailable")
        self.assertEqual(video["glm_null"], [True, True])
        self.assertEqual(video["no_visible_reference_chars"], 24)
        self.assertTrue(video["local_blind_correct"])
        self.assertEqual(median(video["asr_ms"]), 7849)
        self.assertEqual(
            [round(100 * n / video["asr_reference_chars"], 2) for n in video["asr_edits"]],
            [1.09] * 3,
        )

    def test_subtitles_and_timing(self):
        v = self.data["gold"]
        rows = v["captions"]
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["ref_ms"], v["masked_ms"])
        self.assertTrue(
            all(
                0 <= a["ref_ms"] < b["ref_ms"] <= v["duration_ms"]
                for a, b in zip(rows, rows[1:] + [{"ref_ms": v["duration_ms"]}], strict=True)
            )
        )
        self.assertEqual(sum(c["pipeline_ms"] is not None for c in rows), 2)
        self.assertEqual(sum(c["midpoint"] == "exact" for c in rows), 2)
        self.assertEqual(sum(c["midpoint"] == "extra" for c in rows), 3)
        for c in rows:
            self.assertEqual(c["glm_ms"] is None, c["glm"] == "missing")
        errors = [abs(c["glm_ms"] - c["ref_ms"]) for c in rows if c["glm"] == "exact"]
        self.assertEqual((len(errors), mean(errors), max(errors)), (8, 221, 767))
        self.assertEqual(sum(t <= 500 for t in errors), 7)
        scenes = [
            abs(a - b) for a, b in zip(v["scenes_reference_ms"], v["scenes_glm_ms"], strict=True)
        ]
        self.assertEqual(scenes, [100, 200, 0])
