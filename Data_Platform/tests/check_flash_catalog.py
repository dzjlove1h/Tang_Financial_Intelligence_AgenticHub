"""015.9. Capture public category names on demand. The default tests use local data only."""

import argparse
import json
import re
import time
import unittest
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from app.flash.adapters import Reader
from app.flash.models import SHANGHAI, Options
from tests.check_flash_native_labels import _scan, _select

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs" / "026-快讯原生分类目录.json"
MIGRATION = ROOT / "database" / "migrations" / "045_flash_category_catalog.sql"
SUBJECT = "https://www.cls.cn/subject"
NAV = "h3.level-2-nav a[href^='/subject?id=']"
ITEMS = ".subject-list-box > div"
TOPIC = 'a.w-245[href^="/subject/"]'


def _now():
    return datetime.now(SHANGHAI).isoformat(timespec="seconds")


@contextmanager
def _page(platform, target=None):
    reader = Reader(platform, Options(connect_seconds=15, timeout_seconds=40))
    if target:
        reader.target = target
    try:
        reader.open()
        yield reader
        reader.read()
    finally:
        reader.close()


def _unique(names):
    if not names or len(names) != len(set(names)) or any(not n.strip() for n in names):
        raise ValueError("empty or repeated menu item")
    return names


def _jin10():
    with _page("jin10") as reader:
        page = reader.page
        page.locator(".classify .classify-item").first.wait_for()
        if not _select(reader, ".classify .classify-item", "分类"):
            raise RuntimeError("category menu unavailable")
        page.locator(".classify-newest-panel .category-tag.active").first.wait_for()
        previous = None
        for _ in range(10):
            page.wait_for_timeout(700)
            _, state = _scan(reader)
            names = state["channels"]
            if state["tabs"] == ["分类"] and names and names == previous:
                return {"captured_at": _now(), "categories": _unique(names)}
            previous = names
    raise RuntimeError("category menu unstable")


def _links(locator, pattern):
    links = locator.evaluate_all(
        """nodes => nodes.filter(e=>e.checkVisibility() && e.getClientRects().length)
        .map(e=>[e.getAttribute("href"), e.innerText.trim()])"""
    )
    result = {}
    for path, name in links:
        match = re.fullmatch(pattern, path)
        if not match or not name or match[1] in result:
            raise ValueError("unrecognized or repeated subject link")
        result[match[1]] = name
    if not result:
        raise ValueError("empty subject directory")
    return result


def _expand(page):
    nav = page.locator(NAV)
    nav.first.wait_for()
    count = nav.count()
    page.locator('.level-2-nav-box h3 img[alt="arrow"]').click(timeout=6500)
    nav.nth(count).wait_for(timeout=6500)


def _groups():
    with _page("cls", SUBJECT) as reader:
        nav = reader.page.locator(NAV)
        _expand(reader.page)
        names = _links(nav, r"/subject\?id=([0-9]+)")
    return names


def _topics(group_id, name):
    if not re.fullmatch("[0-9]+", group_id):
        raise ValueError("invalid group id")
    with _page("cls", f"{SUBJECT}?id={group_id}") as reader:
        page = reader.page
        cards = page.locator(ITEMS)
        empty = page.locator(".f-l.w-894").get_by_text("当前分类下无数据...", exact=True)
        cards.first.or_(empty).first.wait_for()
        if not page.locator(NAV + ".c-ef9524").count():
            _expand(page)
        if _links(page.locator(NAV + ".c-ef9524"), r"/subject\?id=([0-9]+)") != {group_id: name}:
            raise ValueError("wrong selected group")
        previous = None
        for _ in range(8):
            if cards.count():
                cards.last.scroll_into_view_if_needed()
            page.wait_for_timeout(850)
            reader.read()
            if not cards.count() and empty.is_visible():
                topics = {}
            else:
                topics = _links(cards.locator(TOPIC), r"/subject/([0-9]+)/?")
            if len(topics) != cards.count():
                raise ValueError("missing subject title")
            if topics == previous:
                return {"name": name, "captured_at": _now(), "topics": topics}
            previous = topics
    raise RuntimeError("unstable subject directory")


def _sample(expand=4):
    with _page("cls") as reader:
        page = reader.page
        tabs = page.locator("h3.level-2-nav a")
        tabs.first.wait_for()
        menu = _unique([s.strip() for s in tabs.all_inner_texts()])
        seen = {}
        for step in range(expand + 1):
            if step:
                more = page.get_by_text("加载更多", exact=True)
                if more.count() != 1 or not more.is_visible():
                    break
                more.click(timeout=6000)
            before = set(seen)
            for _ in range(12):
                page.wait_for_timeout(850)
                _, result = _scan(reader)
                if result["tabs"] != ["全部"]:
                    raise RuntimeError("wrong telegraph view")
                for card in result["cards"]:
                    seen[card["id"]] = card["topics"]
                if len(seen.keys() - before) >= 2:
                    break
            if not seen.keys() - before:
                break
        if not seen:
            raise ValueError("no public cards")
        return menu, seen


def _summarize(seen, groups):
    known = {k for group in groups.values() for k in group["topics"]}
    counts = Counter()
    names = {}
    linked = 0
    for topics in seen.values():
        linked += any(i in known for i, _ in topics)
        for i, label in topics:
            if names.setdefault(i, label) != label:
                raise ValueError("conflicting topic names in one window")
            counts[i] += 1
    return {
        "captured_at": _now(),
        "cards": len(seen),
        "tagged": sum(bool(v) for v in seen.values()),
        "matched": linked,
        "topics": {i: [names[i], n] for i, n in counts.most_common()},
    }


def _capture():
    jin10 = _jin10()
    groups = {}
    for group_id, name in _groups().items():
        time.sleep(1)
        groups[group_id] = _topics(group_id, name)
    menu, seen = _sample()
    return {
        "jin10": jin10,
        "cls": {"telegraph_tabs": menu, "groups": groups, "sample": _summarize(seen, groups)},
    }


def _index(groups):
    names = {}
    memberships = {}
    for group_id, group in groups.items():
        for topic_id, name in group["topics"].items():
            if names.setdefault(topic_id, name) != name:
                raise ValueError("one topic ID has multiple names")
            memberships.setdefault(topic_id, []).append(group_id)
    return names, memberships


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        snapshot = json.loads(SNAPSHOT.read_text(encoding="utf8"))
        cls.menu = snapshot["jin10"]
        cls.directory = snapshot["cls"]
        cls.groups = cls.directory["groups"]
        cls.names, cls.memberships = _index(cls.groups)

    def test_jin10_migration_matches_capture(self):
        names = _unique(self.menu["categories"])
        self.assertEqual(len(names), 21)
        sql = MIGRATION.read_text(encoding="utf8")
        self.assertIn(f"TIMESTAMPTZ '{self.menu['captured_at']}'", sql)
        self.assertEqual(
            re.findall(r"\((\d+), '([^']+)'\)", sql),
            [(str(i), name) for i, name in enumerate(names, 1)],
        )

    def test_menu_integrity(self):
        for invalid in [[], ["期货", "期货"], [" "]]:
            with self.assertRaises(ValueError):
                _unique(invalid)
        self.assertEqual(_unique(["期货", "国际期货"]), ["期货", "国际期货"])

    def test_directory_scope_and_counts(self):
        self.assertEqual(len(self.groups), 35)
        self.assertEqual(sum(not g["topics"] for g in self.groups.values()), 5)
        self.assertEqual(len(self.names), 775)
        self.assertEqual(sum(map(len, self.memberships.values())), 1013)
        self.assertEqual(sum(len(v) > 1 for v in self.memberships.values()), 194)
        self.assertEqual(self.groups["1135"]["name"], "港股")
        self.assertEqual(self.names["1135"], "焦点复盘")
        self.assertIn("7373", self.groups["1135"]["topics"])
        self.assertEqual(self.names["7373"], "美股收盘")

    def test_compare_names_by_level(self):
        labels = set(self.menu["categories"])
        self.assertEqual(labels.intersection(self.directory["telegraph_tabs"]), {"公司", "基金"})
        self.assertEqual(
            labels.intersection(g["name"] for g in self.groups.values()),
            {"公司", "基金", "期货", "港股"},
        )
        self.assertFalse(labels.intersection(self.names.values()))

    def test_card_samples(self):
        for key, expected, missing in [
            ("sample", (30, 29, 29), set()),
            ("prior_sample", (32, 28, 26), {"9897", "9198"}),
        ]:
            sample = self.directory[key]
            self.assertEqual((sample["cards"], sample["tagged"], sample["matched"]), expected)
            self.assertEqual(sample["topics"].keys() - self.names.keys(), missing)
            for topic_id, (name, count) in sample["topics"].items():
                if topic_id in self.names:
                    self.assertEqual(name, self.names[topic_id])
                self.assertGreater(count, 0)

    def test_unlisted_topic_and_ambiguous_name(self):
        seen = {
            "1": [("1097", "港股动态"), ("1556", "环球市场情报")],
            "2": [("9198", "地震快讯")],
            "3": [],
        }
        sample = _summarize(seen, self.groups)
        self.assertEqual((sample["cards"], sample["tagged"], sample["matched"]), (3, 2, 1))
        self.assertEqual(sample["topics"]["9198"], ["地震快讯", 1])
        with self.assertRaises(ValueError):
            _index({"1": {"topics": {"2": "甲"}}, "3": {"topics": {"2": "乙"}}})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Print a new public snapshot to stdout")
    if parser.parse_args().live:
        snapshot = _capture()
        _index(snapshot["cls"]["groups"])
        print(json.dumps(snapshot, ensure_ascii=False, indent=2))
    else:
        unittest.main(argv=[__file__])
