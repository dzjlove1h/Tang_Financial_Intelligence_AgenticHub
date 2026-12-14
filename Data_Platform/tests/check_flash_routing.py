"""015.11 fixed routes and ordinary rendered cards. No database or outbound requests."""

import json
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

from app.flash.adapters import ADAPTERS
from app.flash.jin10 import _cards, _scan, _settled
from app.flash.models import Entry, normalize
from app.flash.routing import CLASSES, JIN10, NativeCategory, route

ROOT = Path(__file__).resolve().parents[1]
OBSERVED = datetime(2026, 12, 14, 16, 1, 10, tzinfo=UTC)
CARD = dict(clock="00:00:01", body="正文", important_hint=False, card_id="123", status="active")


class Routes(unittest.TestCase):
    def test_complete_static_catalog(self):
        catalog = json.loads((ROOT / "docs/026-快讯原生分类目录.json").read_text(encoding="utf-8"))
        table = json.loads((ROOT / "app/flash/routes.json").read_text(encoding="utf-8"))
        topics = {
            key: name
            for g in catalog["cls"]["groups"].values()
            for key, name in g["topics"].items()
        }
        pairs = [tuple(pair) for group in table["cls"].values() for pair in group]
        self.assertEqual(len(pairs), 775)
        self.assertEqual(dict(pairs), topics)
        self.assertEqual(list(JIN10), catalog["jin10"]["categories"])
        self.assertEqual(len(JIN10), 21)
        self.assertEqual(
            list(CLASSES.values()), ["A股", "港股", "美股", "商品期货", "宏观金融", "行业公司"]
        )
        for codes in [*table["cls"], *JIN10.values()]:
            self.assertTrue(codes == "-" or set(codes) <= CLASSES.keys())
        self.assertEqual(
            route("jin10", [NativeCategory(name=n) for n in ["石油", "期货", "贵金属", "人物"]]),
            ["商品期货"],
        )
        self.assertEqual(
            route(
                "cls",
                [
                    NativeCategory(id=n, name=t)
                    for n, t in [("1187", "A股资金动向"), ("1105", "龙虎榜")]
                ],
            ),
            ["A股"],
        )
        self.assertEqual(route("cls", [NativeCategory(id="1097", name="美股动态")]), [])

    def test_stable_key_and_no_keywords(self):
        x = normalize("jin10", Entry(**dict(CARD, body="黄金 美股 A股")), OBSERVED)
        self.assertEqual(x["categories"], [])
        self.assertIsNone(x["link"])
        self.assertEqual(x["message_key"], "id:123")
        y = normalize(
            "jin10", Entry(**CARD, native_categories=[{"name": "外汇"}, {"name": "科技"}]), OBSERVED
        )
        self.assertEqual(y["message_key"], x["message_key"])
        self.assertEqual(y["categories"], ["宏观金融", "行业公司"])
        with self.assertRaisesRegex(ValueError, "invalid_card_id"):
            normalize("jin10", Entry(**CARD, link="https://flash.jin10.com/detail/77"), OBSERVED)

    def test_midnight_just_before_local_clock_rollover(self):
        clock = datetime(2026, 12, 14, 15, 59, 59, 696000, tzinfo=UTC)
        item = Entry(**dict(CARD, clock="00:00:00"))
        self.assertEqual(
            normalize("jin10", item, clock)["published_at"], "2026-12-14T16:00:00+00:00"
        )
        self.assertEqual(
            normalize("jin10", item, clock.replace(minute=50))["published_at"],
            "2026-12-13T16:00:00+00:00",
        )

    def test_category_panel_requires_change_and_stability(self):
        reader = Mock()
        reader.page.evaluate.return_value = [["分类"], ["石油"]]
        stop = Mock()
        stop.wait.return_value = False
        prev = {str(i): dict(CARD, card_id=str(i)) for i in range(2, 8)}
        tick = {**prev, "123": CARD}
        shifted = {k: v for k, v in tick.items() if k != "2"}
        current = {"123": CARD}
        with patch(
            "app.flash.jin10._snapshot",
            side_effect=[prev, {}, tick, tick, shifted, shifted, current, current],
        ) as snap:
            self.assertEqual(_settled(reader, "石油", prev, stop), current)
            self.assertEqual(snap.call_count, 8)
        self.assertFalse(_cards([CARD, CARD]))
        self.assertFalse(_cards([dict(CARD, status="withdrawn")]))

    def test_match_all_visible_fields_and_id(self):
        reader = Mock()
        reader.page.evaluate.return_value = [["市场快讯"], []]
        reader.page.evaluate.side_effect = [[["市场快讯"], []], [["分类"], ["美股"]]]
        stop = Mock()
        stop.is_set.return_value = False
        target = {str(i): dict(CARD, card_id=str(i)) for i in range(1, 6)}
        other = {**target}
        for i, (key, value) in enumerate(
            [("clock", "00:00:02"), ("body", "更正"), ("important_hint", True), ("title", "另题")],
            2,
        ):
            other[str(i)] = dict(target[str(i)], **{key: value})
        other["6"] = dict(CARD, card_id="6")
        with (
            patch("app.flash.jin10._snapshot", return_value=target),
            patch("app.flash.jin10._click", return_value=True),
            patch("app.flash.jin10.JIN10", {"美股": "U", "公司": "I"}),
            patch("app.flash.jin10._settled", side_effect=[target, other, other]) as settled,
        ):
            updates, confirmed = _scan(reader, target, stop)
        self.assertEqual(confirmed, 2)
        self.assertEqual([c.args[1] for c in settled.call_args_list], ["美股", "公司", "美股"])
        self.assertEqual(
            updates, [dict(target["1"], native_categories=[{"name": "公司"}, {"name": "美股"}])]
        )


class RenderedCategories(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        browser = driver.chromium.launch(headless=True)
        cls.addClassCleanup(browser.close)
        cls.page = browser.new_page()
        cls.page.route("**/*", lambda r: r.abort())
        cls.script = (ROOT / "app/flash/timeline.js").read_text(encoding="utf-8")

    def read(self, platform, html):
        self.page.goto("about:blank")
        self.page.set_content(html)
        observer = self.page.evaluate_handle(self.script, [platform, ADAPTERS[platform].selector])
        return observer.evaluate("h=>h.read(true)").get("batches")[0]["entries"]

    def test_cls_midnight_and_topic_scope(self):
        card = """<div class="f-l w-894"><div class="p-t-20 p-b-20">
          <div class="c-b m-b-15 o-h f-s-16 w-b-a">
            <div class="f-s-12 f-w-b c-de0422">2026.12.14 星期一</div>
            <div class="c-34304b">23:59:20 <a href="https://www.cls.cn/subject/1105">正文</a></div>
          </div>
          <a href="https://www.cls.cn/detail/4001">详情</a>
          <a href="https://www.cls.cn/subject/1097">港股动态</a>
          <a href="https://www.cls.cn/subject/1097?a=1">港股动态</a>
          <a href="https://other.invalid/subject/1105">其他站</a>
          <a hidden href="https://www.cls.cn/subject/1105">隐藏</a>
          <a href="https://www.cls.cn/subject?id=1187">栏目</a></div>
          <a href="https://www.cls.cn/subject/1105">侧栏</a></div>"""
        (row,) = self.read("cls", card)
        self.assertEqual(row["body"], "正文")
        self.assertFalse(row["important_hint"])
        hot = card.replace("c-34304b", "c-de0422")
        self.assertTrue(self.read("cls", hot)[0]["important_hint"])
        item = normalize("cls", Entry.model_validate(row), OBSERVED)
        self.assertEqual(item["categories"], ["港股"])
        self.assertEqual(item["published_at"], "2026-12-14T15:59:20+00:00")
        ambiguous = card.replace("?a=1", "").replace(">港股动态</a>", ">更名</a>", 1)
        self.assertNotIn("native_categories", self.read("cls", ambiguous)[0])

    def test_jin10_visible_id_without_links_or_unlock_prompts(self):
        card = """<section class="jin-flash-item-container is-normal" id="flash123">
        <div class="jin-flash-item flash"><span class="item-time">00:00:01</span>
        <div class="right-content"><span class="flash-text">正文</span></div>
        <div class="flash-remark">美股</div></div></section>"""
        markup = (
            '<div class="jin-flash_list">'
            + card
            + card.replace("正文", "PLUS PLUS专享快讯，解锁直达")
            + card.replace("is-normal", "is-normal is-plus")
            + "</div>"
        )
        (row,) = self.read("jin10", markup)
        self.assertEqual(row["card_id"], "123")
        self.assertFalse(row.get("native_categories"))
        self.assertIsNone(row["link"])
