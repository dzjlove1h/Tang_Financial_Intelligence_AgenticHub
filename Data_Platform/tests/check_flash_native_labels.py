"""015.8. Offline DOM checks by default. --live uses one isolated public page, no DB."""

import argparse
import json
import re
import time
import unittest
from collections import Counter
from datetime import datetime
from itertools import combinations
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

from app.flash.adapters import ADAPTERS, Reader
from app.flash.models import SHANGHAI, Entry, Options, normalize, utc
from tests.check_jin10_menu import _candidate

PROBE = Path(__file__).with_name("flash_native_labels.js").read_text(encoding="utf-8")
MARKETS = ("A股", "港股", "美股", "期货", "国际期货")


def _scan(reader):
    rows = reader.read(snapshot=True)[0]["entries"]
    result = reader.page.evaluate(
        PROBE, [reader.platform, ADAPTERS[reader.platform].selector, rows]
    )
    reader._check()
    return rows, result


def _fingerprints(rows, result):
    # Internal only. Compare the same visible ID across views, never join on clock or text.
    return {
        c["id"]: (r["clock"], r["body"], r["title"], r["important_hint"])
        for c in result["cards"]
        for r in (rows[c["i"]],)
    }


def _select(reader, css, label):
    control = reader.page.locator(css).filter(has_text=re.compile(r"^\s*" + label + r"\s*$"))
    if control.count() != 1:
        return False
    try:
        control.click(timeout=6000)
    except BrowserTimeout:
        reader._check()
        return False
    return True


def _settled(reader, expected, previous):
    # The tab may change before the result list. Abstain if the transition is uncertain.
    deadline = time.monotonic() + 10
    last = None
    while time.monotonic() < deadline:
        reader.page.wait_for_timeout(700)
        rows, result = _scan(reader)
        ids = _fingerprints(rows, result)
        if (
            result["tabs"] == ["分类"]
            and result["selected"] == [expected]
            and ids
            and ids.keys() != previous.keys()
            and ids == last
        ):
            return ids
        last = ids if result["selected"] == [expected] else None
    return None


def _jin10(reader, rows, result):
    report = {"market_ids": len(result["cards"]), "skipped": result["skipped"]}
    if result["tabs"] != ["市场快讯"] or result["selected"]:
        raise RuntimeError("unexpected default view")
    base = _fingerprints(rows, result)
    if not _select(reader, ".classify .classify-item", "分类"):
        raise RuntimeError("category menu unavailable")
    reader.page.locator(".classify-newest-panel .category-tag.active").first.wait_for(timeout=8000)
    _, panel = _scan(reader)
    report["options"] = list(dict.fromkeys(panel["channels"]))
    report["inline_badges"] = sum(
        bool(set(c["badges"]) & set(report["options"])) for c in result["cards"]
    )
    report["inline_attributes"] = sum(c["fields"] for c in result["cards"])
    sampled = {}
    report["views"] = {}
    if len(panel["selected"]) != 1:
        raise RuntimeError("no single active category")
    for name in dict.fromkeys([panel["selected"][0], *MARKETS]):
        current, details = _scan(reader)
        control = ".categories-scroll-container .category-tag"
        if details["selected"] == [name]:
            previous = base
        else:
            previous = _fingerprints(current, details)
            if name not in report["options"] or not _select(reader, control, name):
                report["views"][name] = "not selected"
                continue
        keys = _settled(reader, name, previous)
        if not keys:
            report["views"][name] = "not confirmed"
            continue
        sampled[name] = keys
        same = keys.keys() & base.keys()
        report["views"][name] = {
            "ids": len(keys),
            "also_in_market": len(same),
            "same_visible_fields": sum(keys[i] == base[i] for i in same),
        }
    memberships = Counter(item for view in sampled.values() for item in view if item in base)
    report["matched_market_ids"] = len(memberships)
    report["multi_market_ids"] = sum(n > 1 for n in memberships.values())
    report["overlap"] = {
        a + " / " + b: len(sampled[a].keys() & sampled[b].keys())
        for a, b in combinations(sampled, 2)
        if sampled[a].keys() & sampled[b].keys()
    }
    return report


def _live(platform):
    reader = Reader(platform, Options(connect_seconds=15, timeout_seconds=40))
    try:
        reader.open()
        # Wait for eligible rendered cards, not a specific first element or a second navigation.
        started = time.monotonic()
        while True:
            reader.page.wait_for_timeout(700)
            rows, result = _scan(reader)
            cards = result["cards"]
            if cards and time.monotonic() - started >= 2:
                break
            if time.monotonic() - started >= reader.options.timeout_seconds:
                raise RuntimeError("no unambiguous public cards")
        start = datetime.now(SHANGHAI).isoformat(timespec="seconds")
        if platform == "cls":
            topics = Counter((i, label) for c in cards for i, label in c["topics"])
            report = {
                "tab": result["tabs"],
                "ids": len(cards),
                "skipped": result["skipped"],
                "with_topics": sum(bool(c["topics"]) for c in cards),
                "with_multiple": sum(len(c["topics"]) > 1 for c in cards),
                "topics": [[*k, n] for k, n in topics.most_common()],
            }
        else:
            checks = []
            for card in cards[:3]:
                row = rows[card["i"]]
                url = _candidate(reader.page, row)
                current, after = _scan(reader)
                checks.append(
                    bool(url)
                    and url.split("/")[-1].removesuffix(".html") == card["id"]
                    and any(
                        c["id"] == card["id"] and current[c["i"]] == row for c in after["cards"]
                    )
                )
            reader.page.mouse.move(3, 130)
            reader.page.wait_for_timeout(500)
            report = _jin10(reader, rows, result)
            report["menu_checked"] = len(checks)
            report["menu_confirmed"] = sum(checks)
        reader.read()
        return {"source": platform, "at": start, **report}
    finally:
        reader.close()


class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        browser = driver.chromium.launch(headless=True)
        cls.addClassCleanup(browser.close)
        cls.page = browser.new_page()
        cls.page.route("**/*", lambda route: route.abort())

    def _probe(self, platform, markup, **values):
        self.page.set_content(markup)
        row = dict(clock="09:30:00", body="例", important_hint=False, title=None, status="active")
        return self.page.evaluate(PROBE, [platform, ".sample", [{**row, **values}]])

    def test_cls_same_card_only(self):
        html = """
        <div class="p-t-20 p-b-20"><div class="sample">09:30:00 例</div>
        <a href="https://www.cls.cn/detail/7">详情</a>
        <a href="https://www.cls.cn/detail/7">评论</a>
        <a href="https://www.cls.cn/subject/1">公告</a>
        <a href="https://www.cls.cn/subject/1">公告</a>
        <a href="https://www.cls.cn/subject/2?x=1">行业</a>
        <a hidden href="https://www.cls.cn/subject/3">隐藏</a>
        <a href="https://other.example/subject/4">第三方</a>
        <a href="https://www.cls.cn/stock?code=abc">证券</a></div>
        <a href="https://www.cls.cn/subject/5">侧栏</a>"""
        result = self._probe("cls", html, link="https://www.cls.cn/detail/7")
        self.assertEqual(result["cards"][0]["topics"], [["1", "公告"], ["2", "行业"]])
        self.assertFalse(self._probe("cls", html, link="https://www.cls.cn/detail/8")["cards"])

    def test_jin10_identity_and_scope(self):
        number = "20261214093000123456"
        nav = """<div class="classify-item active">分类</div>
        <div class="classify-newest-panel"><div class="category-tag active">期货</div></div>"""
        card = f"""<div class="jin-flash-item-container is-normal" id="flash{number}">
        <div class="sample"><span class="item-time">09:30:00</span>
        <div class="right-content"><div class="flash-text">例</div></div>
        <div class="flash-remark"><span class="category-tag">期货</span></div>
        </div></div>"""
        result = self._probe("jin10", nav + card)
        self.assertEqual(result["selected"], ["期货"])
        self.assertEqual(result["cards"], [{"i": 0, "id": number, "badges": [], "fields": False}])
        self.assertFalse(self._probe("jin10", nav + card + card)["cards"])
        for invalid in (card.replace("sample", "sample is-plus"), card.replace(number, "x")):
            self.assertFalse(self._probe("jin10", nav + invalid)["cards"])

    def test_early_tab_change_requires_a_new_stable_list(self):
        rows = [{"clock": "09:30:00", "body": "例", "title": None, "important_hint": False}]

        def selected(value):
            return rows, {"tabs": ["分类"], "selected": ["A股"], "cards": [{"i": 0, "id": value}]}

        answers = [selected("1"), selected("1"), selected("2"), selected("3"), selected("3")]
        with patch(__name__ + "._scan", side_effect=answers) as scan:
            result = _settled(Mock(), "A股", {"1": None})
        self.assertEqual(scan.call_count, 5)
        self.assertEqual(set(result), {"3"})

    def test_classification_cannot_be_used_as_identity(self):
        row = Entry(clock="09:30:00", body="例", important_hint=False)
        at = utc()
        first = normalize("jin10", row, at)
        revised = normalize("jin10", row.model_copy(update={"category": "期货"}), at)
        self.assertNotEqual(first["message_key"], revised["message_key"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=("cls", "jin10"))
    args = parser.parse_args()
    if args.live:
        print(json.dumps(_live(args.live), ensure_ascii=False))
    else:
        unittest.main(argv=[__file__])
