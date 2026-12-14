"""015.5 research only. Local fixtures by default. --live samples public, rendered pages."""

import argparse
import json
import re
import statistics
import time
import unittest
from collections import Counter
from datetime import datetime
from pathlib import Path

from playwright.sync_api import TimeoutError as BrowserTimeout
from playwright.sync_api import sync_playwright

from app.flash.adapters import ADAPTERS, Reader, SourceError
from app.flash.models import SHANGHAI, Options

SOURCE = ADAPTERS["jin10"]
PROBE = Path(__file__).with_name("jin10_menu.js").read_text(encoding="utf-8")
DETAIL = r"""() => {
  const visible = e => e.checkVisibility({visibilityProperty:true,opacityProperty:true}) &&
    e.getClientRects().length > 0 && !e.closest('[hidden],[inert],[aria-hidden=true]');
  const texts = css => [...document.querySelectorAll(".detail-content " + css)]
    .filter(visible).map(e => e.innerText.replace(/\s+/g, " ").trim());
  return {
    time: texts(".content-time"),
    title: texts(".content-title > .flash-title"),
    body: texts(".content-title > div:not(.flash-title)")
  };
}"""


def _candidate(page, row):
    page.mouse.move(3, 130)
    try:
        page.locator(".share-tools-popover:visible,.detail-btn.is-active:visible").first.wait_for(
            state="hidden", timeout=1400
        )
        probe = page.evaluate_handle(PROBE, [SOURCE.selector, row])
        try:
            if not probe.evaluate("p => !!p"):
                return None
            button = probe.get_property("button")
            try:
                button.as_element().hover(timeout=1800)
            finally:
                button.dispose()
            page.wait_for_function("p => !!p.read()", arg=probe, timeout=1400).dispose()
            link = probe.evaluate("p => p.read()")
            page.wait_for_timeout(100)
            if (
                link
                and SOURCE.permalink.fullmatch(link)
                and probe.evaluate("p => p.read()") == link
            ):
                return link
        finally:
            probe.dispose()
    except BrowserTimeout:
        pass
    return None


def _matches(detail, row, date):
    if len(detail["time"]) != 1:
        return False
    label = re.sub(r"\s+|周[一二三四五六日天]", "", detail["time"][0])
    return (
        label == date + row["clock"]
        and detail["body"] == [row["body"]]
        and detail["title"] == ([row["title"]] if row["title"] else [])
    )


def _detail(url, row, date):
    if not SOURCE.permalink.fullmatch(url):
        raise SourceError("invalid_permalink")
    # Reuse the adapter's robots, HTTP refusal, challenge and navigation guards.
    detail = Reader("jin10", Options())
    detail.target = url
    try:
        detail.open()
        detail.page.locator(".detail-content .content-time").first.wait_for(timeout=7000)
        detail.read()
        values = detail.page.evaluate(DETAIL)
        detail.read()
        return _matches(values, row, date)
    finally:
        detail.close()


def _sample():
    reader = Reader("jin10", Options())
    counts = Counter()
    links = {}
    timings = []
    try:
        reader.open()
        page = reader.page
        page.wait_for_timeout(2200)
        first = reader.read(snapshot=True)[0]
        seen = datetime.fromtimestamp(first["seen_ms"] / 1000, SHANGHAI)
        counts["eligible"] = len(first["entries"])
        counts["inline"] = sum(bool(row["link"]) for row in first["entries"])
        rows = [row for row in first["entries"] if row["status"] == "active" and not row["link"]]
        if not rows:
            raise SourceError("no_eligible_rows")
        # Include a marked row if present. At most six cards, twice, in one tab.
        hot = next((i for i, row in enumerate(rows) if row["important_hint"]), None)
        if hot is not None:
            rows.insert(0, rows.pop(hot))
        rows = rows[:6]
        for i in [*range(len(rows)), *reversed(range(len(rows)))]:
            row = rows[i]
            current = reader.read(snapshot=True)[0]["entries"]
            start = time.monotonic()
            link = _candidate(page, row) if current.count(row) == 1 else None
            again = reader.read(snapshot=True)[0]["entries"]
            counts["attempts"] += 1
            if link and again.count(row) == 1:
                counts["candidates"] += 1
                timings.append(round((time.monotonic() - start) * 1000))
                links.setdefault(i, []).append(link)
        print(json.dumps(dict(at=seen.isoformat(), **counts, local_menu_ms=timings)), flush=True)
    finally:
        reader.close()

    stable = {i: pair[0] for i, pair in links.items() if len(pair) == 2 and len(set(pair)) == 1}
    if not stable or len(set(stable.values())) != len(stable):
        raise SourceError("ambiguous_or_missing_candidates")
    counts["stable"] = len(stable)
    counts["median_menu_ms"] = statistics.median(timings)
    for i, link in stable.items():
        row = rows[i]
        counts["important"] += int(row["important_hint"])
        counts["titled"] += int(bool(row["title"]))
        counts["matched"] += int(_detail(link, row, seen.date().isoformat()))
        print(json.dumps(dict(index=i, checked=counts["matched"])), flush=True)
    print(json.dumps(counts))
    if counts["matched"] != len(rows):
        raise SourceError("incomplete_match")


class MenuTests(unittest.TestCase):
    """Untrusted, synthetic cards. No connection to a public website or database."""

    @classmethod
    def setUpClass(cls):
        cls.driver = sync_playwright().start()
        cls.addClassCleanup(cls.driver.stop)
        cls.browser = cls.driver.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.route("**/*", lambda route: route.abort())
        self.url = "https://flash.jin10.com/detail/123"
        self.row = dict(clock="13:09:49", body="样本", title=None, important_hint=False)
        self.page.set_content(f"""<!doctype html>
        <style>
          .detail-btn {{position:absolute; top:100px; left:200px; width:40px; height:25px}}
          .detail-btn:hover {{background:#edf3fa}}
          .share-tools-popover {{position:absolute; top:127px; left:170px; width:100px}}
        </style>
        <main class="jin-flash_list">
          <section class="jin-flash-item-container is-normal">
            <div class="jin-flash-item flash">
              <span class="item-time">13:09:49</span>
              <div class="right-content"><span class="flash-text">样本</span></div>
              <button class="detail-btn">菜单</button>
            </div>
          </section>
        </main>
        <div hidden class="share-tools-popover">
          <a href="https://example.invalid/">分享</a>
          <a id="detail" href="{self.url}?ignore=yes#fragment">详情</a>
        </div>
        <script>
          const btn=document.querySelector(".detail-btn");
          const pop=document.querySelector(".share-tools-popover");
          btn.onmouseenter=()=>{{ btn.classList.add("is-active"); pop.hidden=false }};
        </script>""")

    def _open(self):
        probe = self.page.evaluate_handle(PROBE, [SOURCE.selector, self.row])
        self.addCleanup(probe.dispose)
        self.page.locator(".detail-btn").hover()
        self.assertTrue(probe.evaluate("p => !!p.read()"))
        return probe

    def test_clean_detail_and_reject_other_host(self):
        self.assertEqual(_candidate(self.page, self.row), self.url)
        self.page.evaluate("""() => {
            btn.classList.remove("is-active"); pop.hidden=true;
            document.getElementById("detail").href="https://example.invalid/detail/123";
        }""")
        self.assertIsNone(_candidate(self.page, self.row))

    def test_insert_and_replace(self):
        probe = self._open()
        self.page.evaluate("""() => {
          const list=document.querySelector("main"), added=list.firstElementChild.cloneNode(true);
          added.querySelector(".flash-text").innerText="同秒的另一条";
          added.querySelector("button").remove();
          list.prepend(added);
        }""")
        self.assertTrue(probe.evaluate("p => !!p.read()"))
        self.page.evaluate("() => btn.parentElement.replaceWith(btn.parentElement.cloneNode(true))")
        self.assertIsNone(probe.evaluate("p => p.read()"))

    def test_duplicate_card_and_changed_importance(self):
        probe = self._open()
        self.page.evaluate("""() => {
          const list=document.querySelector("main"), dup=list.firstElementChild.cloneNode(true);
          dup.querySelector("button").remove();
          list.prepend(dup);
        }""")
        self.assertIsNone(probe.evaluate("p => p.read()"))
        self.page.evaluate("""() => {
          document.querySelector("section").remove();
          btn.parentElement.classList.add("is-important");
        }""")
        self.assertIsNone(probe.evaluate("p => p.read()"))

    def test_stale_detached_or_multiple_menus(self):
        probe = self._open()
        self.assertIsNone(self.page.evaluate(PROBE, [SOURCE.selector, self.row]))
        self.page.evaluate("() => pop.style.top='450px'")
        self.assertIsNone(probe.evaluate("p => p.read()"))
        self.page.evaluate(
            "() => {pop.style.top='127px'; document.body.append(pop.cloneNode(true))}"
        )
        self.assertIsNone(probe.evaluate("p => p.read()"))

    def test_detail_must_match_exactly(self):
        self.page.set_content("""<div class="detail-content">
            <div class="content-time">2026-12-14 周一 13:09:49</div>
            <div class="content-title"><div class="flash-title">标题</div><div>样本</div></div>
            </div><aside>另一条</aside>""")
        fields = self.page.evaluate(DETAIL)
        row = dict(self.row, title="标题")
        self.assertTrue(_matches(fields, row, "2026-12-14"))
        self.assertFalse(_matches(fields, row, "2026-12-13"))
        for change in (dict(body="另一条"), dict(title=None), dict(clock="13:09:50")):
            self.assertFalse(_matches(fields, {**row, **change}, "2026-12-14"))


def main() -> None:
    """Run isolated tests, or sample at most six same-day cards. Exit nonzero on mismatch."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Visit Jin10's public pages once")
    if not parser.parse_args().live:
        unittest.main(argv=[__file__])
        return
    try:
        _sample()
    except Exception as exc:
        raise SystemExit(
            exc.reason if isinstance(exc, SourceError) else type(exc).__name__
        ) from None


if __name__ == "__main__":
    main()
