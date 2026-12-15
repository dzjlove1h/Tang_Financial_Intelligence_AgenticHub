"""Exercise preview recovery with local synthetic article documents and isolated storage."""

import os
import unittest
from unittest.mock import Mock, patch

from app.article_detail import article_detail
from app.auth import Actor
from app.db import database
from scripts import repair_wechat_articles as repair
from scripts import wechat_repair_store as store
from scripts.wechat_article_detail import verified_detail
from scripts.wechat_layout import asset_reference
from scripts.wechat_picture_list import Picture, picture_list
from tests import check_wechat_browser as browser
from tests import check_wechat_links as links
from tests.check_wechat_integrity import _png, item


def photo(tag, height=620, width=1080, fmt="png"):
    url = f"https://mmbiz.qpic.cn/sz_mmbiz_{fmt}/example_{tag}/640?wx_fmt={fmt}&from=appmsg"
    return Picture(url, width, height)


FIRST, SECOND = photo(1), photo(2)
TEXT = "前言" + links.BODY + "\n\n甲。图片来源：摄影师\n结尾"


def assignment(pictures):
    records = []
    for url, w, h in pictures:
        escaped = url.replace("&", r"\x26amp;amp;")
        records.append(
            "{cdn_url:'%s', width:'%d' * 1, height:'%d' * 1, "
            "nested:[{watermark_info:{cdn_url:'https://invalid.test/ignore',},},],},"
            % (escaped, w, h)
        )
    return (
        "(function(){try {window.cgiDataNew = {title:'演示文章',"
        "content_noencode:'x ] [ } , picture_page_info_list: [ {',"
        "user_info:{is_paid:'0' * 1, partial_show_mode:'1' * 1,},"
        "picture_page_info_list: [" + "".join(records) + "],};}catch(e){}})();"
    )


def document(pictures, account_id="gh_fixture"):
    original = browser.preview(f'<img data-src="{FIRST.url}"><p>前言</p>', account_id)
    return original.replace(
        "</body>",
        "<script>" + assignment(pictures) + "</script>"
        "<script>consume(window.cgiDataNew.picture_page_info_list);</script></body>",
    )


def parse(pictures, text=TEXT):
    return verified_detail({**item(), "public_text": text}, document(pictures))


class PictureTests(unittest.TestCase):
    def test_extra_format_hints_and_zero_size_vectors_only_supply_evidence(self):
        lazy = SECOND._replace(url=SECOND.url + "&tp=wxpic&wxfrom=5&wx_lazy=1")
        indexed = lazy._replace(url=lazy.url + "#imgIndex=4")
        result = parse([FIRST, indexed])
        self.assertEqual(result["reading_layout"]["counts"]["image_slots"], 2)
        self.assertIn(lazy.url, [a["url"] for a in result["assets"]])
        with self.assertRaises(ValueError):
            picture_list([assignment([lazy._replace(url=lazy.url + "#other")])], "演示文章")
        svg = Picture("https://mmbiz.qpic.cn/mmbiz_svg/abcdef0123/640?from=appmsg", 0, 0)
        article = parse([FIRST, svg, lazy])
        counts = article["reading_layout"]["counts"]
        self.assertEqual(counts["manifest_slots"], 3)
        self.assertEqual(counts["manifest_decorations"], 1)
        self.assertEqual(counts["unplaced_slots"], 1)
        self.assertEqual(counts["image_slots"], 1)
        self.assertFalse(any(a["url"] == svg.url for a in article["assets"]))
        no_anchor = document([FIRST, lazy]).replace(f'<img data-src="{FIRST.url}">', "")
        layout = verified_detail({**item(), "public_text": TEXT}, no_anchor)["reading_layout"]
        self.assertEqual(layout["counts"]["unplaced_slots"], 2)
        self.assertEqual(layout["counts"]["image_slots"], 0)

    def test_order_duplicate_positions_nested_metadata_and_preserved_lines(self):
        retained = TEXT + "\n\n图片来源：另一处\n后文"
        result = parse([FIRST, SECOND, SECOND], retained)
        self.assertEqual(result["public_text"], retained)
        layout = result["reading_layout"]
        self.assertEqual(layout["coverage"], "preview")
        self.assertEqual(layout["counts"]["image_slots"], 3)
        self.assertEqual(layout["counts"]["image_files"], 2)
        self.assertEqual(layout["counts"]["manifest_slots"], 3)
        self.assertEqual(layout["counts"]["unplaced_slots"], 0)
        self.assertEqual(layout["counts"]["reconstructed_slots"], 2)
        images = [a for a in result["assets"] if a["role"] == "image"]
        self.assertEqual([a["url"] for a in images], [FIRST.url, SECOND.url])
        a, b = map(asset_reference, images)
        self.assertEqual(
            [x.get("line", x.get("ref")) for x in layout["blocks"]],
            [a, 1, 2, b, 3, 4, 5, b, 6, 7],
        )
        self.assertEqual(layout["blocks"][3]["placement_basis"], "caption")
        self.assertEqual(layout["blocks"][4]["style"], "caption")
        self.assertEqual(images[-1]["source_width"], SECOND.width)

    def test_reject_dynamic_malformed_duplicate_foreign_and_untrusted_lists(self):
        valid = assignment([FIRST, SECOND])
        self.assertEqual(picture_list([valid], "演示文章"), [FIRST, SECOND])
        for invalid in (
            valid.replace("演示文章", "其他文章"),
            valid.replace("is_paid:'0'", "is_paid:'1'"),
            valid.replace("partial_show_mode:'1'", "partial_show_mode:'0'"),
            valid.replace("'620'", "1 + fetch('anything')"),
            valid.replace("mmbiz.qpic.cn", "unrelated.invalid"),
            valid.replace("mmbiz.qpic.cn", "mmbiz.qpic.cn@invalid.test"),
            valid.replace("wx_fmt=png", "access_token=example"),
            valid.replace("width:", "width:'1',width:"),
            valid.replace("height:'620'", "height:'0'"),
            valid.replace("width:'1080'", "width:'9999999'"),
            valid.replace("height:'620'", "height:[]"),
            valid.replace("title:", "x:" + ("[" * 30) + ("]" * 30) + ",title:"),
            valid.replace("title:", "x:" + ("[1]," * 30000) + "title:"),
            valid.replace("};}", "},dynamic();}"),
            "//" + valid,
            valid + valid,
            valid[:100],
            assignment([SECOND] * 257),
        ):
            with self.assertRaisesRegex(ValueError, "article_picture_list_invalid"):
                picture_list([invalid], "演示文章")
        with self.assertRaises(ValueError):
            picture_list([valid, valid], "演示文章")
        # The verified visible part remains usable when metadata isn't safe.
        result = verified_detail(
            {**item(), "public_text": TEXT},
            document([FIRST, SECOND]).replace("example_2/640?wx_fmt", "example_2/640?sessionid"),
        )
        self.assertTrue(result["reading_layout"]["counts"]["picture_list_invalid"])
        self.assertEqual(result["reading_layout"]["counts"]["image_slots"], 1)

    def test_ambiguous_anchor_or_unaligned_prefix_preserves_dom_and_does_not_append(self):
        for text, pictures in [
            (TEXT, [SECOND, FIRST]),
            ("", [FIRST, SECOND]),
            (TEXT.replace("图片来源", "疑似"), [FIRST, SECOND]),
            (TEXT, [FIRST, SECOND, photo(3)]),
            (TEXT, [FIRST, photo(4, 30)]),
            (TEXT.replace("\n\n", "\n"), [FIRST, SECOND]),
        ]:
            article = parse(pictures, text)
            layout = article["reading_layout"]
            self.assertEqual(layout["counts"]["image_slots"], 1)
            self.assertEqual(len([a for a in article["assets"] if a["role"] == "image"]), 1)
            self.assertEqual(layout["blocks"][-1]["line"], len(article["public_text"].splitlines()))
            self.assertTrue(
                layout["counts"].get("picture_prefix_mismatch")
                or layout["counts"]["unplaced_slots"]
            )
        normal = document([FIRST, SECOND]).replace("anticrawler_goto_link", "normal_link")
        article = verified_detail({**item(), "public_text": TEXT}, normal)
        self.assertNotIn("manifest_slots", article["reading_layout"]["counts"])
        self.assertEqual(article["public_text"], "前言")

    def test_ranked_feature_requires_all_markers_and_does_not_assume_qr_precedes_caption(self):
        retained = (
            "前言与说明\n\n1. 甲（A）\n正文\n\n甲。图片来源：作者\n2. 乙（B）\n正文"
            "\n\n\n章节甲\n正文\n\n\n章节乙\n正文\n\n本文译自：\n原文\n文：作者\n未经许可请勿转载"
            f"\n\n\n关注《{links.ACCOUNT}》微信公众号\n精彩资讯永不错过\n▽"
            "\n\n\n\n\n\n长按图片扫码下载杂志APP"
        )
        divider = photo(3, 76)
        pictures = [
            FIRST,
            divider,
            SECOND,
            divider,
            photo(4, 123),
            photo(5, 123),
            photo(6, 400),
            photo(7, 115),
            photo(8, 248),
            photo(9, 249),
            photo(10, 249),
            photo(11, 20, 640, "gif"),
            photo(12, 299, 900),
        ]
        result = parse(pictures, retained)
        layout = result["reading_layout"]
        self.assertEqual(layout["counts"]["reconstructed_slots"], len(pictures) - 1)
        self.assertEqual(layout["counts"]["image_files"], len(pictures) - 1)
        refs = {asset_reference(a): a for a in result["assets"]}
        ordered = [refs[s["ref"]] for s in layout["blocks"] if "ref" in s]
        self.assertEqual([a["url"] for a in ordered], [p.url for p in pictures])
        self.assertEqual(ordered[-1]["purpose"], "qr")
        self.assertEqual(ordered[-2]["format_hint"], "gif")
        self.assertEqual(ordered[-3]["purpose"], "promotion")
        self.assertEqual(layout["blocks"][-2]["line"], len(retained.splitlines()))
        self.assertEqual(layout["blocks"][-1]["placement_basis"], "template")
        self.assertEqual(sum(s.get("style") == "heading" for s in layout["blocks"]), 4)
        for change in [
            retained.replace("甲。", "别处。"),
            retained.replace("关注《", "关注其他《"),
            retained.replace("▽", " "),
            retained.replace("2. 乙", "3. 乙"),
            retained.replace("章节乙", "正文结束。"),
        ]:
            result = parse(pictures, change)
            self.assertEqual(
                result["reading_layout"]["counts"]["unplaced_slots"], len(pictures) - 1
            )
        for idx in [1, 2, 4, 6, 7, 8, 11, 12]:
            altered = list(pictures)
            altered[idx] = photo(40, 1)
            self.assertEqual(parse(altered, retained)["reading_layout"]["counts"]["image_slots"], 1)


@unittest.skipUnless(os.getenv("WEIXINMP_TEST_DATABASE") == "1", "isolated PostgreSQL/RustFS only")
class RecoveryTests(unittest.TestCase):
    def test_one_download_fails_repair_only_that_file_and_replay_stored_response(self):
        with patch.object(links, "BODY", TEXT):
            sid, link, cid = browser.RecoveryTests().legacy()

        def current():
            return store.targets([str(cid)], None, None, None, 1, None, False)[0]

        def run(*flags):
            opts = repair.options(
                ["--content-id", str(cid), "--apply", "--verify-files", "--attempts", "1", *flags]
            )
            return repair.process(current(), opts)

        def download(request, **kw):
            if request.full_url == SECOND.url:
                raise OSError("isolated test interruption")
            return _png()

        opener = Mock()
        opener.open.side_effect = download
        raw = document([FIRST, SECOND], link["accountId"])
        with (
            patch.object(repair, "request_page", return_value=raw),
            patch("app.media_archive.build_opener", return_value=opener),
            patch("scripts.wechat_article_detail.complete_pictures"),
        ):
            first = run("--refresh")
        self.assertNotIn("error", first, first)
        self.assertEqual(current()["version"], 2)
        opener.open.reset_mock()
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", return_value=opener),
        ):
            partial = run("--reparse")
        self.assertEqual(partial.get("error"), "wechat_archive_incomplete", partial)
        self.assertEqual(opener.open.call_count, 1, partial)
        self.assertEqual(current()["issue"], "wechat_archive_incomplete")
        self.assertEqual(current()["version"], 3)
        with database() as cur:
            cur.execute("SELECT org_id,created_by FROM data.sources WHERE id=%s", (sid,))
            owner = cur.fetchone()
            cur.execute(
                """SELECT status,presentation->>'archive_error' AS err FROM data.content_objects
                WHERE content_id=%s AND version=3 AND presentation ? 'archive_error'""",
                (cid,),
            )
            self.assertEqual(
                [dict(r) for r in cur.fetchall()], [dict(status="reference", err="OSError")]
            )
            cur.execute(
                """SELECT count(*) AS n FROM data.content_objects old JOIN data.content_objects new
                     ON old.content_id=new.content_id AND old.sha256=new.sha256
                     AND old.source_url=new.source_url AND old.object_key<>new.object_key
                    WHERE old.content_id=%s AND old.version=2 AND new.version=3
                      AND new.presentation->>'reused_from_version'='2'""",
                (cid,),
            )
            self.assertEqual(cur.fetchone()["n"], 2)
        actor = Actor(owner["org_id"], owner["created_by"], "admin")
        self.assertEqual(article_detail(cid, actor, None).ready_media_count, 1)
        opener.open.reset_mock()
        opener.open.side_effect = [_png("orange")]
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", return_value=opener),
        ):
            fixed = run("--media-only")
            self.assertNotIn("error", fixed, fixed)
            self.assertEqual(fixed["transfers"], 1)
            self.assertEqual(opener.open.call_args.args[0].full_url, SECOND.url)
            replay = run("--reparse")
        self.assertNotIn("error", replay, replay)
        self.assertEqual(
            (replay["requests"], replay["transfers"], replay["new_versions"]), (0, 0, 0)
        )
        self.assertEqual(opener.open.call_count, 1)
        detail = article_detail(cid, actor, None)
        self.assertEqual(detail, article_detail(cid, actor, 3))
        self.assertEqual(article_detail(cid, actor, 2).image_count, 1)
        self.assertEqual(detail.body_text, article_detail(cid, actor, 1).body_text)
        self.assertEqual(detail.layout_source, "reconstructed")
        self.assertEqual(detail.source_preview.reconstructed_slots, 1)
        self.assertEqual(detail.source_preview.manifest_slots, 2)
        self.assertEqual(detail.source_preview.unplaced_slots, 0)
        self.assertEqual(detail.content_status, "partial")
        self.assertEqual((detail.image_count, detail.ready_media_count), (2, 2))
        self.assertEqual(
            [b.placement_basis for b in detail.content_blocks if b.type == "image"],
            [None, "caption"],
        )
        self.assertEqual(current()["issue"], "article_preview_only")
