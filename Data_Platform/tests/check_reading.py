"""Reader contract, including repeated placements and untrusted public markup."""

import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image

from app.article_detail import _blocks
from app.reading import presentation
from app.reading_images import inspect_image, thumbnail
from scripts.wechat_article_detail import verified_detail
from scripts.wechat_layout import asset_reference, reading_layout
from scripts.wechat_media import article_media
from scripts.wechat_reading_export import reading_export
from scripts.weixinmp_adapter import observation
from tests.check_weixinmp import ACCOUNT, PAYLOAD


def asset(role="image", ref=None, status="ready", digest="same", **meta):
    kind = "video" if role in {"player", "video"} else "image"
    return dict(
        id=str(uuid4()),
        content_id=str(uuid4()),
        version=2,
        kind=kind,
        status=status,
        media_type="image/png" if kind == "image" else "video/mp4",
        stored=status == "ready",
        presentation=dict(role=role, ref=ref, **meta),
        sha256=digest,
    )


class ReadingTest(unittest.TestCase):
    def test_repeated_positions_and_marks(self):
        fragment = """<h2>标题</h2><p>前言😀<b>内容</b><img alt="图表" data-src="https://mmbiz.qpic.cn/p">图后
            <a href="javascript:alert(1)">文本</a></p><script>忽略</script>
            <img data-src="https://mmbiz.qpic.cn/p"><p>尾段</p>"""
        text, layout = reading_layout(fragment)
        self.assertEqual(text, "标题\n前言😀内容\n图后\n文本\n尾段")
        files = article_media(fragment, "", [])
        self.assertEqual(len(files), 1)
        img = asset(ref=asset_reference(files[0]))
        mode, blocks = _blocks(text, layout, [asset("cover"), img])
        self.assertEqual(mode, "original")
        self.assertEqual(
            [b.type for b in blocks],
            ["paragraph", "paragraph", "image", "paragraph", "paragraph", "image", "paragraph"],
        )
        self.assertEqual((blocks[0].style, blocks[0].level), ("heading", 2))
        self.assertEqual(blocks[2].alt, "图表")
        self.assertEqual(blocks[2].url, blocks[5].url)
        mark = blocks[1].marks[0]
        self.assertTrue(mark.bold)
        self.assertEqual(blocks[1].text[mark.start : mark.end], "内容")
        self.assertFalse(blocks[4].marks)
        self.assertEqual([b.text for b in _blocks(text, layout, [])[1]], text.splitlines())

    def test_table_lists_and_safe_links(self):
        text, layout = reading_layout(
            "<blockquote>引用</blockquote><hr><ol><li>一</li></ol>"
            "<table><tr><th>收入</th><td>10</td></tr></table>"
            '<a href="https://example.org">链接</a><a href="https://example.org/?token=ab">不应转发</a>'
        )
        mode, blocks = _blocks(text, layout, [])
        self.assertEqual(mode, "original")
        self.assertEqual(
            [b.style for b in blocks],
            ["quote", "divider", "list_item", "table_cell", "table_cell", "body"],
        )
        self.assertTrue(blocks[2].ordered)
        self.assertTrue(blocks[3].header)
        self.assertEqual((blocks[4].table, blocks[4].row, blocks[4].column), (1, 1, 2))
        self.assertEqual([m.href for m in blocks[-1].marks], ["https://example.org"])

    def test_cover_priority_and_counts(self):
        files = [
            asset("poster"),
            asset("image", candidate=True, width=640, height=360, position=4),
            asset("cover"),
            asset("player", status="reference"),
        ]
        result = presentation("wechat", 451, files)
        self.assertEqual(result["cover"].source, "original")
        self.assertTrue(result["cover"].repeated_in_body)
        self.assertEqual(result["reading_minutes"], 2)
        self.assertEqual(result["image_count"], 1)
        self.assertEqual(result["video_count"], 1)
        self.assertEqual(result["ready_media_count"], 1)
        self.assertEqual(result["content_status"], "partial")
        self.assertEqual(presentation("douyin", 0, files[:1])["cover"].source, "video_poster")
        self.assertEqual(presentation("wechat", 0, files[1:2])["cover"].source, "inline")
        self.assertEqual(presentation("xiaohongshu", 0, files[1:2])["cover"].source, "gallery")
        self.assertEqual(presentation("wechat", 0, files[3:])["content_status"], "unavailable")
        self.assertEqual(presentation("x", 0, [])["content_status"], "missing")
        self.assertIsNone(presentation("x", 5, [])["cover"])

    def test_missing_positions_do_not_guess(self):
        files = [
            asset("cover", status="pending"),
            asset(candidate=False),
            asset(candidate=True, width=600, height=350),
            asset(candidate=True, width=1000, height=500),
        ]
        self.assertEqual(presentation("wechat", 0, files)["cover"].width, 1000)
        self.assertEqual(_blocks("旧文", None, files)[0], "grouped")
        self.assertEqual(
            _blocks("旧文", {"schema": 1, "blocks": [{"line": 2}]}, files)[0], "grouped"
        )
        self.assertEqual(_blocks("旧文", None, [])[0], "text")
        self.assertEqual(_blocks("", None, []), ("empty", []))
        self.assertEqual(len(_blocks("旧文", None, files)[1]), 4)

    def test_identity_checks(self):
        item = observation(PAYLOAD, ACCOUNT, None)
        page = f"""<h1 id="activity-name">测试文章</h1>
        var msg_link = "https://mp.weixin.qq.com/s/TestEntry";
        var user_name = "gh_test_weixinmp";
        var ct = "1796801700";
        <a id="js_name">{ACCOUNT}</a>
        <div id="js_content"><img data-src="https://mmbiz.qpic.cn/p"></div>"""
        item["published_precision"] = "day"
        detail = verified_detail(item, page)
        self.assertFalse(detail["public_text"])
        self.assertEqual(len(detail["reading_layout"]["blocks"]), 1)
        for part in ("gh_test_weixinmp", "TestEntry", ACCOUNT, "测试文章"):
            with self.subTest(part=part), self.assertRaises(ValueError):
                verified_detail(item, page.replace(part, "other"))
        with self.assertRaisesRegex(ValueError, "article_publication_mismatch"):
            verified_detail(
                {**item, "published_precision": "minute", "published_at": "2020-01-01T00:00:00Z"},
                page,
            )

    def test_public_read_strips_private_parameters_and_refuses_redirects(self):
        with (
            patch("scripts.wechat_reading_export.verify.shell_path", return_value="pwsh"),
            patch(
                "scripts.wechat_reading_export.subprocess.run",
                return_value=Mock(stdout='{"code":302}'),
            ) as run,
        ):
            response = reading_export({**PAYLOAD, "url": PAYLOAD["url"] + "&pass_ticket=private"})
            self.assertEqual(response["readingError"], "redirect")
            self.assertEqual(
                run.call_args.kwargs["input"], "https://mp.weixin.qq.com/s/TestEntry\n"
            )
            result = reading_export({**PAYLOAD, "url": "https://example.org/s/TestEntry"})
            self.assertNotIn("readingPage", result)
            run.assert_called_once()

    def test_bounded_geometry_and_thumbnail(self):
        for codec in ("PNG", "JPEG", "WEBP", "GIF"):
            stream = BytesIO()
            Image.new("RGB", (1024, 512), "navy").save(stream, codec)
            data = stream.getvalue()
            measured = inspect_image(data[:30] if codec == "WEBP" else data)
            self.assertEqual(measured, dict(width=1024, height=512, candidate=codec != "GIF"))
            with Image.open(BytesIO(thumbnail(data))) as small:
                self.assertEqual((small.format, small.size), ("WEBP", (384, 192)))
        self.assertEqual(inspect_image(b"bad"), {})
        with self.assertRaises(ValueError):
            thumbnail(b"bad")
