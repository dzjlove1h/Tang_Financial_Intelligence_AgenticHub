"""Replay old index editions without treating an index timestamp as publisher evidence."""

import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from app.db import database
from app.reading import incomplete_articles
from scripts import audit_wechat_articles as audit
from scripts import persist_wechat_history as history
from scripts import repair_wechat_articles as repair
from scripts import wechat_decoration as ornaments
from scripts import wechat_repair_store as store
from scripts.wechat_article_detail import identify_page, verified_detail
from scripts.wechat_layout import matches_rendered_list, reading_layout
from scripts.wechat_picture_layout import _agenda, _blank_runs, _essay, _section_breaks
from scripts.wechat_reading_export import request_page
from tests import check_wechat_browser as browser
from tests import check_wechat_links as links
from tests.check_wechat_integrity import URL, _png, item, page
from tests.check_wechat_pictures import photo

PUBLISHED = datetime.fromtimestamp(1796801700, UTC)
INDEXED = PUBLISHED - timedelta(seconds=895)
ICON = f'<img data-src="{browser.DOT}" data-type="svg" style="width:19.6354px !important;">'
VECTOR = (
    b'<svg xmlns="http://www.w3.org/2000/svg" x="0px" y="0px" viewBox="0 0 81.5 81.5" '
    b'style="vertical-align: middle; max-width: 100%; width: 100%;" width="100%">'
    b'<path fill="rgb(62,62,62)" d="M10 0L0 10L10 20Z"/></svg>'
)


def _old() -> dict:
    obs = item()
    del obs["collector_account_id"]
    return dict(
        obs,
        published_at=INDEXED.isoformat(),
        index_url="https://example.invalid/index",
        public_text="",
        assets=[],
    )


def _row() -> dict:
    obs = _old()
    return dict(
        id=str(uuid4()),
        version=1,
        account=obs["account"],
        title=obs["title"],
        external_content_id=obs["article_id"],
        source_url=URL,
        external_account_id=None,
        has_html=False,
        raw_status="ready",
        body_text="",
        published_at=INDEXED,
        precision=None,
    )


def _album() -> str:
    return f"""<html><head><meta property="og:title" content="演示文章"></head>
    <body><div id="js_article"><div id="js_share_content_page_hd">
    <div id="img_swiper"><div id="img_list"></div></div></div>
    <div id="js_base_container"></div></div><script>
    (function() {{ try {{ window.cgiDataNew = {{
      base_resp: {{ret: '0' * 1}}, user_info: {{is_paid: '0' * 1}},
      page_type: '2' * 1, item_show_type: '8' * 1, type: '9' * 1,
      title: '演示文章', content_noencode: '前文\\x0a后文',
      user_name: 'gh_fixture', nick_name: '{links.ACCOUNT}', link: '{URL}',
      ori_create_time: '1796801700' * 1, cdn_url: 'https://mmbiz.qpic.cn/mmbiz_jpg/TestImage1/0',
      picture_page_info_list: [
        {{cdn_url: 'https://mmbiz.qpic.cn/mmbiz_jpg/TestImage1/0',width:'750',height:'1334',is_qr_code:'0'}},
        {{cdn_url: 'https://mmbiz.qpic.cn/mmbiz_png/TestImage2/0',width:'256',height:'256',is_qr_code:'1'}},
        {{cdn_url: 'https://mmbiz.qpic.cn/mmbiz_jpg/TestImage1/0',width:'750',height:'1334',is_qr_code:'0'}},
      ],
    }}; }} catch (e) {{}} }})();
    </script><script>function load() {{window.cgiDataNew = other();}}</script></body></html>"""


class AlbumTests(unittest.TestCase):
    def test_class_only_images_require_an_independent_exact_full_list(self):
        src = '<img data-src="https://mmbiz.qpic.cn/mmbiz_jpg/TestImage1/0">'
        second = src.replace("jpg/TestImage1", "png/TestImage2")
        spacer = '<img class="rich_pages wxw-img">'
        data = _album().split("<script>", 1)[1].split("</script>", 1)[0]
        data = data.replace("item_show_type: '8'", "item_show_type: '0'").replace(
            "page_type: '2',", ""
        )
        html = page(src + spacer + spacer + second + src).replace(
            "</body>", "<script>" + data + "</script></body>"
        )
        counts = verified_detail(item(), html)["reading_layout"]["counts"]
        self.assertEqual((counts["img_tags"], counts["image_slots"]), (5, 3))
        self.assertEqual((counts["missing_source"], counts["empty_image_tags"]), (0, 2))
        for changed in [
            html.replace(spacer, '<img class="rich_pages wxw-img" alt="无法加载">', 1),
            html.replace(spacer, "<img>", 1),
            html.replace("is_paid: '0'", "is_paid: '1'"),
            html.replace(src, "", 1),
            html.replace(second + src, src + second),
            html.replace("title: '演示文章'", "title: '另一篇'"),
            html.replace("picture_page_info_list:", "other:"),
        ]:
            result = verified_detail(item(), changed)["reading_layout"]["counts"]
            self.assertEqual(result["missing_source"], 2)

    def test_photo_message_orders_all_slides_before_its_caption(self):
        article = verified_detail(item(), _album())
        self.assertEqual(article["public_text"], "前文\n后文")
        layout = article["reading_layout"]
        blocks = layout["blocks"]
        self.assertEqual([b.get("line") for b in blocks], [None, None, None, 1, 2])
        self.assertEqual(blocks[0], blocks[2])
        self.assertNotEqual(blocks[0], blocks[1])
        self.assertEqual(layout["counts"]["img_tags"], 0)
        self.assertEqual(layout["counts"]["album_slots"], 3)
        self.assertEqual(layout["counts"]["image_files"], 2)
        first, second, cover = article["assets"]
        self.assertEqual(first["source_width"], 750)
        self.assertAlmostEqual(first["source_ratio"], 1334 / 750)
        self.assertEqual(second["purpose"], "qr")
        self.assertEqual(cover["cover_source"], "original")
        multiline = (
            _album()
            .replace("演示文章", r"演示\x0a文章")
            .replace(r'content="演示\x0a文章"', r'content="演示\n文章"')
        )
        self.assertEqual(verified_detail(item(), multiline)["public_text"], article["public_text"])

    def test_photo_message_fails_closed_on_ambiguous_or_private_pages(self):
        for a, b in [
            ("is_paid: '0'", "is_paid: '1'"),
            ("is_paid: '0'", "partial_show_mode: '1', is_paid: '0'"),
            ("type: '9'", "type: '8'"),
            ("'750'", "computeWidth()"),
            ("'750'", "'750',width:'900'"),
            ("mmbiz.qpic.cn", "localhost"),
            ("gh_fixture", "gh_other"),
            (links.ACCOUNT, "其他发布者"),
            (URL, URL + "2"),
            ("演示文章", "标题被改"),
            ('id="img_list"', 'id="other"'),
            ("</body>", "环境异常，完成验证</body>"),
            ("</html>", ""),
        ]:
            with self.subTest(replaced=a), self.assertRaises(ValueError):
                verified_detail(item(), _album().replace(a, b))


class PlacementTests(unittest.TestCase):
    def test_essay_requires_one_gap_and_an_exact_previous_footer(self):
        lines = [
            "前言",
            "导语",
            "",
            "承接",
            "01",
            "开篇",
            "02",
            "正文",
            "",
            "reference：",
            "来源",
            "",
            "也许你还想看：",
            "",
            "推荐甲",
            "",
            "推荐乙",
        ]
        pictures = [photo(1), photo(2, fmt="gif")]
        gaps = _blank_runs(lines, 2)
        lookup = Mock(return_value=True)
        positions, _, _ = _essay(lines, gaps, pictures, lookup)
        self.assertEqual([p.before for p in positions], [3, len(lines)])
        lookup.assert_called_once_with(pictures[-1].url, ["也许你还想看：", "推荐甲", "推荐乙"])
        self.assertIsNone(_essay(lines, gaps, pictures, None))
        self.assertIsNone(_essay(lines, gaps, pictures, Mock(return_value=False)))
        self.assertIsNone(_essay(lines, gaps, list(reversed(pictures)), lookup))
        self.assertIsNone(_essay(lines, [*gaps, (17, 1)], pictures, lookup))

    def test_agenda_uses_only_explicit_gaps_before_ordered_takeaways(self):
        cue = ["立即扫码报名", "获取完整议程和直播链接", "↓↓↓"]
        lines = ["前言", *cue]
        for day, n in enumerate([2, 1], 1):
            lines.append(f"Day {day}")
            for f in range(n):
                lines += [
                    f"分论坛{f + 1}",
                    "标题",
                    "解读",
                    "",
                    "不可错过的三点：",
                    "1",
                    "甲",
                    "2",
                    "乙",
                    "3",
                    "丙",
                ]
        lines += [*cue, "", "END"]
        pictures = [photo(i) for i in range(3)] + [photo(4, 7600), photo(5)]
        gaps = _blank_runs(lines, 2)
        lookup = Mock(return_value=True)
        positions, _, _ = _agenda(lines, gaps, pictures, lookup)
        self.assertEqual(
            [lines[p.before] for p in positions[:-1]], ["不可错过的三点："] * 3 + ["END"]
        )
        lookup.assert_called_once_with(pictures[-1].url, ["END"])
        self.assertIsNone(_agenda(lines, gaps, pictures, Mock(return_value=False)))
        self.assertIsNone(_agenda(lines, gaps[1:], pictures, lookup))
        self.assertIsNone(_agenda(lines, gaps, [photo(7), *pictures], lookup))
        for key in ("分论坛2", "Day 2", "不可错过的三点：", "2", "END"):
            changed = lines.copy()
            changed[lines.index(key)] = "其他"
            self.assertIsNone(_agenda(changed, gaps, pictures, lookup))

    def test_vector_pairs_are_boundaries_only_and_qr_requires_a_scan_prompt(self):
        lines = [
            "引子",
            "01",
            "甲",
            "",
            "",
            "02",
            "乙",
            "",
            "",
            "03",
            "丙",
            "04",
            "尾声",
            "微信号：abc",
            "扫码关注",
            "",
            "团队介绍",
        ]
        u, v, w = [photo(i, 0, 0, "svg") for i in range(3)]
        data = [u, v, photo(3), u, v, photo(4), w, photo(5, 800, 800), u, v]
        gaps = _blank_runs(lines, 2)
        positions, _, _ = _section_breaks(lines, gaps, data)
        self.assertEqual([p.before for p in positions], [5, 9, 16])
        self.assertEqual(positions[-1].purpose, "qr")
        for n, other in [(3, w), (4, u), (5, v), (7, photo(5)), (9, photo(6))]:
            modified = data.copy()
            modified[n] = other
            self.assertIsNone(_section_breaks(lines, gaps, modified))
        lines[14] = "阅读更多"
        self.assertIsNone(_section_breaks(lines, gaps, data))


class TimeEvidenceTests(unittest.TestCase):
    def test_encoded_iframe_attribute_cannot_hide_a_verified_video_poster(self):
        fragment = (
            '<iframe data-mpvid="match" src="https://mp.weixin.qq.com/mp/video" '
            'data-cover="http%3A%2F%2Fmmbiz.qpic.cn%2Fposter"></iframe>'
        )
        data = """<script>video_page_infos: [
            {video_id:'match', cover_url:'https://mmbiz.qpic.cn/poster',
             mp_video_trans_info:[{url:'https://mpvideo.qpic.cn/demo.mp4?auth_key=temporary'}]},
            {video_id:'other', cover_url:'https://mmbiz.qpic.cn/another'}]</script>"""
        html = page(fragment).replace("</body>", data + "</body>")
        assets = verified_detail(item(), html)["assets"]
        player = next(a for a in assets if a["role"] == "player")
        self.assertEqual(player["poster"], "https://mmbiz.qpic.cn/poster")
        self.assertFalse(player["downloadable"])
        self.assertEqual([a["url"] for a in assets if a["role"] == "poster"], [player["poster"]])
        unknown = verified_detail(item(), html.replace('data-mpvid="match"', 'data-mpvid="absent"'))
        self.assertFalse(any(a["role"] == "poster" for a in unknown["assets"]))

    def test_leading_live_card_requires_an_exact_old_prefix_and_body(self):
        card = (
            '<mp-common-videosnap data-type="live" data-noticeid="test" data-nickname="某某" '
            'data-desc="今晚 直播" data-intro="主题"></mp-common-videosnap>'
        )
        body = '<p>开始</p><img data-src="https://mmbiz.qpic.cn/a"><p>结尾</p>'
        old = "某某\n，\n今晚 直播\n预约\n主题\n\n开始\n结尾"
        detail = verified_detail(dict(item(), public_text=old), page(card + body))
        layout = detail["reading_layout"]
        self.assertEqual(detail["public_text"], "某某，今晚 直播 预约 主题\n开始\n结尾")
        self.assertEqual(layout["counts"]["paragraphs"], 3)
        self.assertEqual(layout["counts"]["video_slots"], 0)
        self.assertEqual(layout["blocks"][0], dict(line=1, style="caption"))
        self.assertEqual([b.get("line") for b in layout["blocks"]], [1, 2, None, 3])
        replay = verified_detail(dict(item(), public_text=detail["public_text"]), page(card + body))
        self.assertEqual(replay["reading_layout"], layout)
        for previous, raw in [
            ("", card + body),
            (old + "更多", card + body),
            (old, card + card + body),
            (old, body + card),
            (old, card.replace("某某", "其他") + body),
            (old, "<template>" + card + "</template>" + body),
        ]:
            other = verified_detail(dict(item(), public_text=previous), page(raw))
            self.assertEqual(other["public_text"], "开始\n结尾")

    def test_reprint_can_only_upgrade_an_exact_unique_whole_copy_with_no_files(self):
        refs = [dict(role="image", kind="image", url="https://other.invalid/a", marker="")]
        row = dict(
            _row(),
            body_text="前文\n后文",
            assets=refs,
            text_provenance="attributed_reprint",
            unarchived_reprint=True,
        )
        pic = '<img data-src="https://mmbiz.qpic.cn/a">'
        fragment = f"<p>导读</p><p>前文</p>{pic}<p>后文</p><p>署名</p>"
        current = verified_detail(item(), page(fragment))
        self.assertEqual(store.guard_edition(row, current), "complete_reprint")
        for prior, raw in [
            (dict(row, unarchived_reprint=False), fragment),
            (dict(row, text_provenance=None), fragment),
            (dict(row, layout={"blocks": []}), fragment),
            (dict(row, assets=[dict(refs[0], url="https://mmbiz.qpic.cn/b")]), fragment),
            (row, fragment.replace("后文", "后")),
            (row, fragment.replace("前文", "加前文")),
            (row, fragment + fragment),
            (row, fragment.replace(pic, "")),
        ]:
            with self.assertRaisesRegex(ValueError, "article_text_conflict"):
                store.guard_edition(prior, verified_detail(item(), page(raw)))

    def test_tiny_inline_vector_needs_consistent_width_and_inert_path(self):
        hints = verified_detail(item(), page(ICON + ICON))["image_hints"]
        self.assertEqual([h["icon_width"] for h in hints.values()], [20])
        for style in [
            "",
            "width:100%",
            "width:25px",
            "width:20px;min-width:700px",
            "width:20px;height:200px",
            "width:20px;width:40px",
        ]:
            with self.subTest(style=style):
                other = ICON.replace("width:19.6354px !important;", style)
                for fragment in (other, ICON + other, other + ICON):
                    hints = verified_detail(item(), page(fragment)).get("image_hints", {})
                    self.assertFalse(any("icon_width" in h for h in hints.values()))
        ornaments._validate_vector(VECTOR, inline=True)
        with self.assertRaises(ValueError):
            ornaments._validate_vector(VECTOR)
        for data in (
            VECTOR.replace(b"100%;", b"url(https://invalid);"),
            VECTOR.replace(b"<path", b'<path onclick="x()"'),
            VECTOR.replace(b"62,62,62", b"62,62,263"),
            VECTOR.replace(b"</svg>", b"<script/></svg>"),
            VECTOR.replace(b"81.5 81.5", b"81.5 250"),
        ):
            with self.assertRaises(ValueError):
                ornaments._validate_vector(data, inline=True)

    def test_only_list_boundaries_can_consume_old_markers(self):
        body, layout = reading_layout(
            "<p>前面</p><ul><li>甲</li><li>乙</li></ul><ol><li>丙</li><li>丁</li></ol><p>结尾</p>"
        )
        self.assertTrue(
            matches_rendered_list("前面\n\n◦ 甲\n• 乙\n1. 丙\n2. 丁\n结尾", body, layout)
        )
        for old in [
            "前面\n◦ 甲\n• 乙\n2. 丙\n1. 丁\n结尾",
            "前面\n◦ 甲\n• 乙\n1. 丙\n2. 丁\n• 结尾",
            "前面\n◦ 甲\n• 乙\n1. 改\n2. 丁\n结尾",
            "前面◦ 甲\n• 乙\n1. 丙\n2. 丁\n结尾",
        ]:
            self.assertFalse(matches_rendered_list(old, body, layout))

    def test_description_must_be_unambiguous_and_cannot_replace_a_layout(self):
        row = dict(_row(), body_text="摘要", assets=[])
        opts = repair.options(["--content-id", row["id"], "--inspect"])
        a = '<meta name="description" content="摘要">'
        b = '<meta property="og:description" content="摘要">'
        cover = dict(role="cover", kind="image", url="https://mmbiz.qpic.cn/cover", marker="")
        for head, current, proven in [
            (a + b, row, True),
            (a + b, dict(row, assets=[cover]), True),
            (a + b, dict(row, assets=[dict(cover, role="image")]), False),
            (a, row, False),
            (a + a + b, row, False),
            (a + b.replace("摘要", "不同"), row, False),
            (a + b, dict(row, layout={"blocks": []}), False),
            (a + b, dict(row, body_text="摘要。"), False),
        ]:
            raw = page("<p>不是摘要的完整文章</p>").replace("</head>", head + "</head>")
            with (
                patch.object(repair, "request_page", return_value=raw),
                patch.object(store, "index_timestamp", return_value=True),
            ):
                report = repair.process(current, opts)
            if proven:
                self.assertEqual(report.get("text_basis"), "index_description", report)
            else:
                self.assertEqual(report.get("error"), "article_text_conflict", report)
        prior = dict(row, assets=[dict(cover, url="https://mmbiz.qpic.cn/other")])
        detail = verified_detail(item(), page().replace("</head>", a + b + "</head>"))
        with (
            patch.object(store, "index_timestamp", return_value=True),
            self.assertRaisesRegex(ValueError, "article_media_conflict"),
        ):
            store.guard_edition(prior, detail)

    def test_http_notice_never_becomes_an_article_or_an_arbitrary_redirect(self):
        for notice, code in [
            ("该公众号已迁移<a id='js_access_msg'>访问文章</a>", "account_moved"),
            ("该内容已被发布者删除", "publisher_deleted"),
            ("此内容因违规无法查看", "publisher_restricted"),
            ("普通页面", None),
            ("环境异常，完成验证后继续 该内容已被发布者删除", None),
        ]:
            data = json.dumps({"code": 200, "page": notice})
            evidence = {}
            with (
                self.subTest(notice=notice),
                patch("scripts.wechat_reading_export.verify.shell_path", return_value="pwsh"),
                patch(
                    "scripts.wechat_reading_export.subprocess.run", return_value=Mock(stdout=data)
                ) as get,
                self.assertRaisesRegex(ValueError, "article_body_missing|verification_required"),
            ):
                request_page(URL, evidence)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(evidence.get("notice"), code)
            self.assertNotIn("page", evidence)

    def test_title_drops_invisible_spacing_only(self):
        raw = page().replace("演示文章", "\ufeff演示文 章\u200b")
        self.assertEqual(identify_page(item(), raw)["title"], "演示文章")
        for title in ("演示文章！", "演示文", "演示\u200d文章", "\u200b"):
            with (
                self.subTest(title=title),
                self.assertRaisesRegex(ValueError, "article_title_mismatch"),
            ):
                identify_page(item(), page().replace("演示文章", title))

    def test_refresh_failure_is_not_an_archive_failure(self):
        old = dict(_row(), body_text="保留的正文")
        failure = dict(source="http", phase="deferred", error="verification_required")
        received = store._receipt(old, failure)
        self.assertEqual(received["refresh_error"], "verification_required")
        self.assertNotIn("error", received)
        self.assertIn("error", failure)
        for changes in (
            {"source": "manifest"},
            {"source": "saved"},
            {"phase": "raw"},
            {"phase": "media"},
            {"phase": "stage"},
            {"new_versions": 1},
            {"recovery_error": "failed"},
        ):
            self.assertIn("error", store._receipt(old, dict(failure, **changes)))
        for changes in (
            {"issue": "archive_incomplete"},
            {"body_text": ""},
            {"raw_status": "pending"},
        ):
            self.assertIn("error", store._receipt(dict(old, **changes), failure))

    def test_index_date_needs_a_proven_origin(self):
        for updates in [
            dict(title="异文"),
            dict(account="不同号"),
            dict(article_id="Different"),
            dict(article_url=URL + "2"),
            dict(published_at=PUBLISHED.isoformat()),
            dict(published_precision="minute"),
            dict(web_response={}),
            dict(index_url=None),
        ]:
            with (
                self.subTest(updates=updates),
                patch.object(
                    store,
                    "_stored_document",
                    return_value={"observations": {"rss": dict(_old(), **updates)}},
                ),
            ):
                self.assertFalse(store.index_timestamp(_row()))
        for key in ["weixinmp", "unknown", "feedly", "rss"]:
            with (
                self.subTest(origin=key),
                patch.object(
                    store, "_stored_document", return_value={"observations": {key: _old()}}
                ),
            ):
                self.assertEqual(store.index_timestamp(_row()), key in {"feedly", "rss"})

    def test_strict_identity_and_shanghai_day_are_still_required(self):
        r = _row()
        args = repair.options(["--content-id", r["id"], "--inspect"])
        for changed, raw, error in [
            (dict(precision="minute"), page(), "article_publication_mismatch"),
            (dict(layout={"blocks": []}), page(), "article_publication_mismatch"),
            ({}, page().replace("1796801700", "1796888100"), "article_publication_mismatch"),
            ({}, page().replace("演示文章", "不同标题"), "article_title_mismatch"),
            ({}, page(url=URL + "2"), "article_identity_mismatch"),
            ({}, page().replace(links.ACCOUNT, "别的公众号"), "article_publisher_mismatch"),
            (dict(body_text="完全不同的文本"), page(), "article_text_conflict"),
            ({}, page(), None),
        ]:
            with (
                self.subTest(changed=changed, error=error),
                patch.object(repair, "request_page", return_value=raw) as get,
                patch.object(
                    store, "_stored_document", return_value={"observations": {"feedly": _old()}}
                ),
            ):
                result = repair.process(dict(r, **changed), args)
                self.assertEqual(result.get("error"), error, result)
                self.assertEqual(get.call_count, 1)
                if not error:
                    self.assertEqual(result["index_delta_seconds"], 895)
                    self.assertEqual(result["phase"], "inspect")


@unittest.skipUnless(os.getenv("WEIXINMP_TEST_DATABASE") == "1", "isolated database only")
class TimeStoreTests(unittest.TestCase):
    def test_inline_decoration_is_private_and_retried_only_once(self):
        sid, payload = links.StoreTest().fixture()
        html = page("<p>正文</p>" + ICON + ICON, payload["accountId"])
        opts = repair.options(["--source-id", sid, "--url", URL, "--apply", "--attempts", "1"])
        vectors = Mock()
        vectors.open.side_effect = [browser.vector(b"<script/>"), browser.vector(VECTOR)]
        http = Mock()
        http.open.side_effect = lambda *a, **kw: _png()
        with (
            patch.object(repair, "request_page", return_value=html) as fetch,
            patch.object(ornaments, "build_opener", return_value=vectors),
            patch("app.media_archive.build_opener", return_value=http),
        ):
            first = repair.process(store.url_target(sid, URL), opts)
            self.assertEqual(first.get("failed"), {"invalid_wechat_decoration": 1}, first)
            cid = first["content_id"]
            opts = repair.options(
                ["--content-id", cid, "--media-only", "--verify-files", "--apply"]
            )
            ok = repair.process(store.url_target(sid, URL), opts)
            self.assertEqual(ok["archived"], {"decoration": 1}, ok)
            again = repair.process(store.url_target(sid, URL), opts)
            self.assertEqual(
                (
                    again["new_versions"],
                    again["transfers"],
                    fetch.call_count,
                    vectors.open.call_count,
                ),
                (0, 0, 1, 2),
            )
        result = next(
            r
            for r in audit.scan(inspect_raw=False, verify_files=False, workers=1)
            if r["id"] == cid
        )
        self.assertEqual(
            (result["images"], result["decorations"], result["status"]), (0, 1, "ready")
        )

    def test_replay_summary_and_list_from_recovery_with_no_new_request(self):
        for old, mark, body, basis in [
            (
                "旧索引短描述",
                '<meta name="description" content="旧索引短描述"><meta property="og:description" content="旧索引短描述">',
                "<p>作者正式发布的正文和插图</p>",
                "index_description",
            ),
            (
                "保留清单\n• 第一点\n• 第二点",
                "",
                "<p>保留清单</p><ul><li>第一点</li><li>第二点</li></ul>",
                "rendered_list",
            ),
        ]:
            sid, payload = links.StoreTest().fixture()
            legacy = dict(_old(), public_text=old)
            state = dict(
                account=links.ACCOUNT,
                articles={"OfflineTest": {"observations": {"feedly": legacy}}},
            )
            self.assertFalse(
                history.persist(state, False, source_id=sid, reading_repair=True)["failures"]
            )
            row = store.url_target(sid, URL)
            cid = str(row["id"])
            args = repair.options(["--content-id", cid, "--apply", "--verify-files"])
            html = page(body, payload["accountId"]).replace("</head>", mark + "</head>")
            with (
                patch.object(repair, "request_page", return_value=html),
                patch.object(
                    store, "guard_edition", side_effect=ValueError("article_text_conflict")
                ),
            ):
                conflict = repair.process(row, args)
            self.assertTrue(conflict.get("has_html"), conflict)
            http = Mock()
            http.open.side_effect = lambda *a, **kw: _png()
            with (
                patch.object(repair, "request_page", side_effect=AssertionError),
                patch("app.media_archive.build_opener", return_value=http),
            ):
                restored = repair.process(store.url_target(sid, URL), args)
                self.assertNotIn("error", restored, restored)
                self.assertEqual(
                    (restored["version"], restored["requests"], restored.get("text_basis")),
                    (2, 0, basis),
                )
                current = store.url_target(sid, URL)
                self.assertEqual(current["body_text"], reading_layout(body)[0])
                repeat = repair.process(current, args)
                self.assertNotIn("error", repeat, repeat)
                self.assertEqual(
                    (repeat["new_versions"], repeat["transfers"], repeat["requests"]), (0, 0, 0)
                )
            with database() as cur:
                cur.execute(
                    """SELECT i.payload->>'body_text' AS body FROM data.content_versions v JOIN data.manual_inputs i ON i.id=v.input_id WHERE v.content_id=%s AND v.version=1""",
                    (cid,),
                )
                self.assertEqual(cur.fetchone()["body"], old)

    def test_failed_refresh_retains_readable_version_and_checkpoint(self):
        sid, _ = links.StoreTest().fixture()
        legacy = dict(_old(), public_text="原版正文仍可读")
        state = dict(
            account=links.ACCOUNT, articles={"OfflineTest": {"observations": {"feedly": legacy}}}
        )
        self.assertFalse(
            history.persist(state, False, source_id=sid, reading_repair=True)["failures"]
        )
        row = store.url_target(sid, URL)
        cid = str(row["id"])
        args = repair.options(["--content-id", cid, "--apply"])
        with patch.object(
            repair, "request_page", side_effect=ValueError("verification_required")
        ) as fetch:
            failed = repair.process(row, args)
            self.assertEqual(failed["error"], "verification_required")
            held = store.targets([cid], None, None, None, 1, None, True, True)[0]
            self.assertEqual(held["refresh_error"], "verification_required")
            self.assertEqual(held["version"], row["version"])
            self.assertEqual(held["body_text"], legacy["public_text"])
            stopped = repair.process(held, args)
            self.assertEqual((stopped["source"], stopped["requests"]), ("checkpoint", 0))
            self.assertEqual(fetch.call_count, 1)
        with database() as cur:
            self.assertFalse(incomplete_articles(cur, [{**held, "platform": "wechat"}]))
        stored = next(
            r
            for r in audit.scan(inspect_raw=False, verify_files=False, workers=1)
            if r["id"] == cid
        )
        self.assertEqual(stored["status"], "ready")
        self.assertTrue(stored["refresh_failed"])
        self.assertTrue(stored["verification_pending"])
        self.assertEqual(stored["error"], "verification_required")
        store.record(
            held, dict(stopped, source="manifest", phase="manifest", error="no_media_manifest")
        )
        self.assertTrue(store.targets([cid], None, None, None, 1, None, True, True))

    def test_recover_time_after_parser_interruption_and_preserve_old_version(self):
        sid, payload = links.StoreTest().fixture()
        state = dict(
            account=links.ACCOUNT, articles={"OfflineTest": {"observations": {"rss": _old()}}}
        )
        self.assertFalse(
            history.persist(state, False, source_id=sid, reading_repair=True)["failures"]
        )
        r = store.url_target(sid, URL)
        self.assertTrue(store.index_timestamp(r))
        self.assertEqual(r["published_at"], INDEXED)
        cid = str(r["id"])
        with self.assertRaisesRegex(ValueError, "snapshot_checksum_mismatch"):
            store.index_timestamp({**r, "sha256": "0" * 64})
        args = repair.options(["--content-id", cid, "--apply"])
        with (
            patch.object(
                repair, "request_page", return_value=page(account_id=payload["accountId"])
            ),
            patch.object(
                repair, "structure_page", side_effect=ValueError("article_media_unresolved")
            ),
        ):
            interrupted = repair.process(r, args)
        self.assertEqual(interrupted.get("error"), "article_media_unresolved", interrupted)
        back = store.url_target(sid, URL)
        self.assertTrue(back["has_html"])
        self.assertNotEqual(back["object_key"], r["object_key"])
        self.assertTrue(store.index_timestamp(back))
        http = Mock()
        http.open.side_effect = lambda *a, **kw: _png()
        with (
            patch.object(repair, "request_page", side_effect=AssertionError),
            patch("app.media_archive.build_opener", return_value=http),
        ):
            done = repair.process(back, args)
            self.assertNotIn("error", done, done)
            self.assertEqual(
                (done["requests"], done["version"], done["index_delta_seconds"]), (0, 2, 895)
            )
            current = store.url_target(sid, URL)
            self.assertEqual(current["published_at"], PUBLISHED)
            self.assertEqual(current["precision"], "minute")
            repeat = repair.process(current, args)
            self.assertNotIn("error", repeat, repeat)
            self.assertEqual(
                (repeat["new_versions"], repeat["transfers"], repeat["requests"]), (0, 0, 0)
            )
        with database() as cur:
            cur.execute(
                "SELECT version,reading_repair FROM data.content_versions WHERE content_id=%s ORDER BY version",
                (cid,),
            )
            self.assertEqual(
                [(x["version"], x["reading_repair"]) for x in cur.fetchall()],
                [(1, True), (2, True)],
            )
            cur.execute(
                "SELECT count(*) n FROM data.content_processing_runs WHERE content_id=%s", (cid,)
            )
            self.assertEqual(cur.fetchone()["n"], 0)
