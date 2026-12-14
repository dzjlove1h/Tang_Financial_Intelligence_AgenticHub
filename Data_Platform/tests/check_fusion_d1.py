"""D1: synthetic manifests and time-coded inputs. No DB or network."""

from unittest import TestCase

from app.analysis_manifest import build_manifest
from app.fusion_inputs import assemble, chunks
from tests.check_local_evidence import sample


def picture():
    return {
        "id": "ocr",
        "result_sha256": "hash",
        "rows": [
            {
                "seq": 1,
                "text": "EPS 1.20",
                "bbox": [0, 0.5, 1, 1],
                "quality": "candidate",
                "structured": {"line": [1, 1, 1]},
            }
        ],
    }


class Inputs(TestCase):
    def test_long_paragraph_and_final_risk_are_preserved(self):
        row, _ = sample(0)
        body = "首段\n\n" + "收入并未增长。" * 6000 + "\n尾段风险为汇兑损失。"
        row["snapshot"] = {"body_text": body, "title": "测试"}
        material = assemble(build_manifest(row, []), row["snapshot"], "某账号", {})
        parts = chunks(material.units)
        self.assertGreater(len(parts), 3)
        self.assertEqual(parts[-1][-1]["text"], "尾段风险为汇兑损失。")
        self.assertEqual(material.units[-1]["location"]["paragraph_id"], "p4")
        self.assertEqual(material.header["author_origin"], "account")
        self.assertIsNone(material.header["published_at"])
        for e in material.units:
            loc = e["location"]
            i = loc["start"] + loc["offset"]
            self.assertEqual(body[i : i + loc["length"]], e["text"])
        self.assertEqual({u["id"] for p in parts for u in p}, {u["id"] for u in material.units})

    def test_image_only_gap_and_two_occurrences(self):
        row, objs = sample()
        manifest = build_manifest(row, objs[:8] + objs[9:])
        data = assemble(
            manifest, row["snapshot"], None, {("image", o["id"]): picture() for o in objs}
        )
        self.assertEqual(len(data.units), 19)
        self.assertEqual(data.units[8]["location"]["page_no"], 10)
        self.assertEqual(data.coverage["gaps"], [{"ordinal": 9, "reason": "missing"}])
        self.assertNotEqual(data.units[0]["id"], data.units[1]["id"])

    def test_title_poster_or_player_is_insufficient(self):
        row, objs = sample(2)
        row["snapshot"] = {"title": "本标题不构成事实"}
        objs[0].update(role="poster")
        objs[1].update(role="player", kind="video", status="reference")
        data = assemble(build_manifest(row, objs), row["snapshot"], None, {})
        self.assertEqual(data.coverage["state"], "insufficient_material")
        self.assertEqual(chunks(data.units), [])

    def test_original_order_and_video_coordinates(self):
        row, objs = sample(2)
        row.update(platform="wechat", video_mode=True, video_allowed=True)
        objs[0]["ref"] = "pic"
        objs[1].update(kind="video", ref="v", role="video")
        row["snapshot"] = {
            "body_text": "标题\n说明",
            "reading_layout": {
                "schema": 1,
                "blocks": [
                    {"line": 1, "style": "heading"},
                    {"ref": "pic"},
                    {"line": 2},
                    {"ref": "v"},
                ],
            },
        }
        video = {
            "id": "v",
            "result_sha256": "vh",
            "result_meta": {"coverage": {"state": "partial", "duration_ms": 2000}},
            "rows": [
                {
                    "seq": 1,
                    "structured": {
                        "id": "group",
                        "possible_conflicts": [],
                        "sources": [
                            {
                                "kind": "speech",
                                "start_ms": 500,
                                "end_ms": 1250,
                                "text": "收入",
                                "quality": "candidate",
                            },
                            {
                                "kind": "subtitle",
                                "start_ms": 500,
                                "end_ms": 3000,
                                "text": "越界",
                                "quality": "candidate",
                            },
                        ],
                    },
                }
            ],
        }
        result = assemble(
            build_manifest(row, objs),
            row["snapshot"],
            None,
            {("image", objs[0]["id"]): picture(), ("video", objs[1]["id"]): video},
        )
        self.assertEqual(
            [e["kind"] for e in result.units], ["paragraph", "image", "paragraph", "speech"]
        )
        self.assertEqual(result.units[-1]["location"]["start_ms"], 500)
        self.assertIn("invalid_time", [g["reason"] for g in result.coverage["gaps"]])
        self.assertEqual(result.coverage["state"], "partial")

    def test_overlapping_chunk_ids_do_not_change(self):
        units = [
            {"id": str(i), "text": "头" * 200, "kind": "paragraph", "quality": "source"}
            for i in range(50)
        ]
        parts = chunks(units)
        self.assertGreater(len(parts), 1)
        self.assertEqual(parts[0][-1], parts[1][0])
