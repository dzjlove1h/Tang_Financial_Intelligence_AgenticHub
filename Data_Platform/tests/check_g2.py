"""G2. Mock model, real image decoding and database order, no external accesses."""

import base64
import hashlib
import io
import json
import os
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from app import manual_image as vision
from app.ai_media import Asset
from app.analysis_manifest import Manifest
from app.manual_call import send
from tests.check_deepseek_summary import sample_image
from tests.manual_samples import ENV, response


def png(w, h):
    img = Image.new("RGB", (w, h), "white")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def item(text, tile=1, kind="table_row", quality="candidate"):
    return dict(text=text, tile=tile, kind=kind, quality=quality)


def page(*items, material="evidence", truncated=False):
    return response(
        json.dumps(dict(material=material, truncated=truncated, items=items), ensure_ascii=False)
    )


class VisionCheck(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ENV, clear=True))
        self.call = self.enterContext(patch("app.ai_media.request_json"))
        self.get = self.enterContext(
            patch("app.ai_media.object_store.client")
        ).return_value.get_object

    def run_case(self, raw, reply, sha=None):
        self.call.return_value = reply
        self.get.return_value = {"Body": io.BytesIO(raw)}
        asset = Asset("fixture", sha or hashlib.sha256(raw).hexdigest(), "image/png")
        return vision.analyze(asset, send)

    def test_original_figure_table_formula(self):
        raw = sample_image()
        result = self.run_case(
            raw,
            page(
                item("收入 | 1,200.00 | -3.22%"),
                item("x²/(1+r)ⁿ", kind="formula"),
                item("K 线收盘价[不清]", kind="chart"),
                item("黑色上升曲线", kind="figure", quality="uncertain"),
            ),
        )
        payload = self.call.call_args.args[2]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        data = payload["messages"][0]["content"][0]["image_url"]["url"]
        self.assertEqual(base64.b64decode(data.split(",")[1]), raw)
        self.assertEqual(result.meta["uncertain"], 2)
        self.assertEqual(result.rows[0]["text"], "收入 | 1,200.00 | -3.22%")
        self.assertEqual(result.rows[1]["text"], "x²/(1+r)ⁿ")
        self.assertIsNone(result.rows[0]["confidence"])
        self.assertEqual(result.rows[2]["quality"], "uncertain")

    def test_tile_boundary_and_order(self):
        result = self.run_case(
            png(200, 4500),
            page(
                item("结论", 3, "paragraph"),
                item("行 | -12", 1),
                item("行 | -12", 2),
                item("行 | +12", 2),
                item("行 | -12", 3),
            ),
        )
        self.assertEqual(
            [r["text"] for r in result.rows], ["行 | -12", "行 | +12", "结论", "行 | -12"]
        )
        self.assertEqual(result.rows[0]["structured"]["also_tiles"], [2])
        regions = result.meta["tiles"]
        self.assertTrue(regions[0][3] > regions[1][1])
        self.assertEqual(regions[-1][3], 1)
        self.assertEqual(len(self.call.call_args.args[2]["messages"][0]["content"]), 4)
        self.call.assert_called_once()

    def test_unreadable_decorative_and_invalid(self):
        raw = png(20, 20)
        for state in ("unreadable", "non_content"):
            result = self.run_case(raw, page(material=state))
            self.assertEqual(result.meta["material"], state)
            self.assertFalse(result.rows)
        for answer in (
            page(item("fake", 2)),
            page(),
            page(item("未知"), truncated=True),
            page(item("fake"), material="non_content"),
            response('{"items":[],"items":[]}'),
            response("非 JSON"),
            page(item("fake", kind="instruction")),
        ):
            with self.assertRaises(ValueError):
                self.run_case(raw, answer)

    def test_corrupt_or_oversize_never_called(self):
        with self.assertRaises(ValueError):
            self.run_case(png(20, 20), page(), "0" * 64)
        with self.assertRaises(ValueError):
            self.run_case(png(10, 20000), page())
        with self.assertRaises(ValueError):
            self.run_case(b"wrong", page())
        self.call.assert_not_called()

    def test_order_exclusion_dedup_and_recipe(self):
        blocks = [
            dict(
                block_kind="image",
                availability="ready" if page_no else "excluded",
                object_id=str(uuid4()),
                page_no=page_no,
                media_sha256=sha * 64,
            )
            for page_no, sha in ((None, "a"), (1, "c"), (2, "b"), (3, "c"))
        ]
        m = Manifest("s", "c", 1, "gallery", blocks, {}, "rev", None)
        self.assertEqual([r.sha256[0] for r in vision.ordered_images(m, [3, 2, 1])], ["c", "b"])
        self.assertEqual([r.sha256[0] for r in vision.ordered_images(m, [2])], ["b"])
        self.assertFalse(vision.ordered_images(m, []))
        old = vision.recipe()
        with patch.dict(os.environ, {"DP_MM_IMAGE_REVISION": "next"}):
            self.assertNotEqual(old, vision.recipe())
        with patch.object(vision, "PROMPT", "new"):
            self.assertNotEqual(old, vision.recipe())
