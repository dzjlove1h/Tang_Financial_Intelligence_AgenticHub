# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pythonnet==3.2.1"]
# ///
"""Windows worker entry point for the original v1 reader, with bounded UIA polling."""

import ctypes
import json
import re
import sys
import time
from datetime import date, timedelta
from importlib import import_module
from urllib.parse import parse_qsl, urlsplit

if __name__ == "__main__" and sys.argv[1:] == ["--probe"]:
    # uv's script environment is reusable. Never initialize UI Automation during this probe.
    import pythonnet

    if sys.maxsize <= 2**32 or not callable(pythonnet.load):
        sys.exit(1)
    sys.stdout.buffer.write(sys.executable.encode())
    sys.exit(0)

from scripts.collector_timing import measure_stage

v1 = import_module("tools.WeixinMp-Python-Windows-x64.WeixinMp-Python-Windows-x64.WeixinMp")


class SerialReader(v1.WeixinAutomation):
    """Use the v1 reader's account checks, page ownership and no-mouse input guards."""

    _opening_profile = True

    def wait(
        self, read, message: str | None = None, seconds: float = v1.REQUEST_TIMEOUT
    ) -> object | None:
        """Check immediately and poll quickly on transitions, retaining the original deadline."""
        deadline = time.monotonic() + seconds
        delay = 0.04
        while time.monotonic() < deadline:
            try:
                result = read()
                if result is not None:
                    return result
            except self.ui_errors:
                pass
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.16)
        if message:
            raise RuntimeError(message)
        return None

    @measure_stage("wechat_search")
    def search(self, query: str, *, reuse_exact: bool = False) -> tuple:
        """Measure search separately from opening the profile and article."""
        self._opening_profile = True
        return super().search(query, reuse_exact=reuse_exact)

    def open_tab(self, click, locate, message, owned_tabs) -> tuple:
        """Measure the two v1 navigation steps without changing tab ownership checks."""
        stage = "wechat_profile" if self._opening_profile else "wechat_article"
        self._opening_profile = False
        with measure_stage(stage):
            return super().open_tab(click, locate, message, owned_tabs)

    def click(self, item, host) -> None:
        """Prefer native tab selection without changing the input method for other controls."""
        if item.Current.ControlType == self.types.TabItem:
            selection = self.pattern(item, self.ui.SelectionItemPattern.Pattern)
            if selection is not None:
                if not selection.Current.IsSelected:
                    selection.Select()
                    return
        super().click(item, host)

    def _rows(self, root, condition):
        # Cache just this snapshot. Never retain cached controls across navigation.
        request = self.ui.CacheRequest()
        for prop in (
            self.element.NameProperty,
            self.element.ControlTypeProperty,
            self.element.IsEnabledProperty,
        ):
            request.Add(prop)
        active = request.Activate()
        try:
            return root.FindAll(self.scope.Descendants, condition)
        finally:
            active.Dispose()

    def account_cards(self, document) -> list:
        """Read names in one UIA request and exclude similarly named mini-programs."""
        buttons = self.condition((self.element.ControlTypeProperty, self.types.Button))
        cards = []
        for item in self._rows(document, buttons):
            label = item.Cached.Name or ""
            desc = v1.ACCOUNT_DESCRIPTION.search(label)
            if desc and not v1.OTHER_SEARCH_RESULT.search(label[: desc.start()]):
                cards.append((item, label))
        return cards

    _card_day = staticmethod(v1.published_day)

    def newest_card(self, profile, article_title: str | None = None) -> tuple | None:
        """Keep the newest dated, enabled card using cached values from the same snapshot."""
        kind = self.element.ControlTypeProperty
        condition = self.ui.OrCondition(
            self.condition((kind, self.types.Text)), self.condition((kind, self.types.Button))
        )
        day = best = None
        wanted = v1.normalized_text(article_title) if article_title else None
        for item in self._rows(profile, condition):
            row = item.Cached
            label = (row.Name or "").strip()
            if row.ControlType == self.types.Text:
                day = self._card_day(label) or day
            elif day and row.IsEnabled and label and label not in ("更多", "查看更多", "查看全部"):
                if wanted is not None and v1.normalized_text(v1.card_title(label)) != wanted:
                    continue
                if best is None or day > best[1]:
                    best = item, day
        return best


class LinkReader(SerialReader):
    """V1 no-mouse discovery only. All full-article readers remain independent."""

    step = "search"

    def _search_cards(self, query: str) -> tuple:
        return self.search(query, reuse_exact=True)

    def _open_card(self, read_card, card, day, title, host):
        self.click(card, host)

    def read_latest(self, query: str, subject: str, owned_tabs: list, **selection) -> dict:
        """Identify the account and its latest link, or fail before reading any article body."""
        host, cards = self._search_cards(query)
        prefix = query.casefold()
        matches = [
            button
            for button, label in cards
            if (label.casefold() == prefix or label.casefold().startswith(prefix + " "))
            and subject.casefold() in label.casefold()
        ]
        if not matches:
            raise RuntimeError("weixinmp_account_not_found")
        if len(matches) != 1:
            raise RuntimeError("weixinmp_account_ambiguous")
        self.step = "profile"
        profile_host, profile = self.open_tab(
            lambda: self.click(matches[0], host),
            lambda: next(self.browser_pages(v1.PROFILE_PAGE, showName=query), None),
            "weixinmp_profile_not_rendered",
            owned_tabs,
        )
        account = dict(parse_qsl(urlsplit(self.value(profile)).query)).get("userName")
        if not account:
            raise RuntimeError("weixinmp_article_identity_mismatch")
        self.step = "card"
        with measure_stage("wechat_card"):
            tab = self.wait(
                lambda: self.find(profile, self.element.NameProperty, "文章", self.types.TabItem),
                "weixinmp_article_card_missing",
            )
            self.click(tab, profile_host)
            before = {
                v1.public_article_url(self.value(doc))
                for _, doc in self.browser_pages(v1.ARTICLE_PAGE)
            }

            def ready_card():
                row = self.newest_card(profile)
                if row and (
                    self.clickable_bounds(row[0]) is not None
                    or self.pattern(row[0], self.ui.InvokePattern.Pattern) is not None
                ):
                    title = v1.card_title(row[0].Current.Name or "")
                    if title:
                        return row[0], row[1], title
                return None

            card, day, title = self.wait(ready_card, "weixinmp_article_card_missing")

        self.step = "article"

        def locate():
            for handle, doc in self.browser_pages(v1.ARTICLE_PAGE):
                link = v1.public_article_url(self.value(doc))
                if not link or link in before:
                    continue
                # A new address alone might belong to another window. Require the card title.
                heading = self.find(
                    doc, self.element.AutomationIdProperty, "activity-name", visible=False
                )
                actual = (heading.Current.Name or "").strip() if heading is not None else ""
                if not actual or v1.normalized_text(actual) != v1.normalized_text(title):
                    continue
                return handle, link, actual
            return None

        _, link, actual = self.open_tab(
            lambda: self._open_card(ready_card, card, day, title, profile_host),
            locate,
            "weixinmp_article_link_not_exposed",
            owned_tabs,
        )
        return dict(
            account=query, accountId=account, title=actual, publishedAt=day.isoformat(), url=link
        )

    @measure_stage("wechat_close")
    def close_tabs(self, owned_tabs: list) -> None:
        """Only close the tabs identified by the original V1 ownership checks."""
        super().close_tabs(owned_tabs)


class RenderedReader(LinkReader):
    """Capture the verified article in the same owned tab before V1 releases it."""

    @staticmethod
    def _card_day(label: str, today: date | None = None) -> date | None:
        # Recent entries have no numeric date. The article's publication minute must
        # still agree with this calendar day before the worker accepts the handoff.
        match = re.fullmatch(r"(?:星期|周)([一二三四五六日天])(?:\s+\d{1,2}:\d{2})?", label)
        if not match:
            return v1.published_day(label)
        day = today or date.today()
        weekday = "一二三四五六日".index(match[1].replace("天", "日"))
        return day - timedelta(days=(day.weekday() - weekday) % 7)

    @staticmethod
    def _names(cards: list) -> frozenset[str]:
        # Compare only public account names. Descriptions and update times can change.
        return frozenset(
            v1.normalized_text(v1.ACCOUNT_DESCRIPTION.split(label, maxsplit=1)[0]).casefold()
            for _, label in cards
        )

    def submit_search(self, handle, window, field, query: str) -> None:
        """Remember the previous results before V1 submits a new search. Propagate UI failures."""
        old = self.find_page(window, v1.SEARCH_PAGE, type="51")
        self._before = self._names(self.account_cards(old)) if old is not None else frozenset()
        super().submit_search(handle, window, field, query)

    def _search_cards(self, query: str) -> tuple:
        self._before = frozenset()
        handle, cards = super()._search_cards(query)
        prefix = query.casefold()
        if any(
            label.casefold() == prefix or label.casefold().startswith(prefix + " ")
            for _, label in cards
        ):
            return handle, cards

        # A new search URL can precede the replacement of the previous result list.
        observed = self._names(cards)

        def refreshed():
            nonlocal observed
            window = self.root(handle)
            for kind in ("51", "0"):
                page = self.find_page(window, v1.SEARCH_PAGE, type=kind, query=query)
                if page is None:
                    continue
                current = self.account_cards(page)
                if any(
                    label.casefold() == prefix or label.casefold().startswith(prefix + " ")
                    for _, label in current
                ):
                    return current
                if kind == "51":
                    observed = self._names(current)
                for item in self.elements(page, self.types.Text):
                    message = (item.Current.Name or "").strip()
                    if message in ("请完成验证", "安全验证", "点击完成验证", "请完成安全验证"):
                        raise RuntimeError("weixinmp_verification_required")
                    if any(
                        word in message for word in ("操作过于频繁", "搜索过于频繁", "搜索太频繁")
                    ):
                        raise RuntimeError("weixinmp_search_limited")
            return None

        with measure_stage("wechat_search"):
            initial_wait = 3.5
            current = self.wait(refreshed, seconds=initial_wait)
            if not current and self._before and observed == self._before:
                # The URL already changed, but the client is still painting the
                # previous search. Poll this page without another desktop submission.
                current = self.wait(refreshed, seconds=v1.REQUEST_TIMEOUT - initial_wait)
        if not current and self._before and observed == self._before:
            raise RuntimeError("weixinmp_search_stale")
        if not current and observed:
            raise RuntimeError("weixinmp_no_exact_account")
        return handle, current or []

    def _open_card(self, read_card, card, day, title, host):
        # The initial card may be detached by a profile refresh during tab enumeration.
        def current():
            row = read_card()
            if row and row[1] == day and v1.normalized_text(row[2]) == v1.normalized_text(title):
                return row[0]
            return None

        self.click(self.wait(current, "weixinmp_card_changed", seconds=2.5), host)

    @measure_stage("wechat_body")
    def _rendered(self, link: dict) -> dict:
        self.step = "body"
        empty = None

        def scan():
            nonlocal empty
            for _, doc in self.browser_pages(v1.ARTICLE_PAGE):
                if v1.public_article_url(self.value(doc)) != link["url"]:
                    continue

                def label(key):
                    control = self.find(doc, self.element.AutomationIdProperty, key, visible=False)
                    return (
                        v1.normalized_text(control.Current.Name or "")
                        if control is not None
                        else ""
                    )

                if label("activity-name") != v1.normalized_text(link["title"]):
                    continue
                author = label("js_name")
                if not author:
                    continue
                if author.casefold() != v1.normalized_text(link["account"]).casefold():
                    raise RuntimeError("article_publisher_mismatch")
                published = self.article_publication(doc, with_time=True)
                if not published:
                    continue
                text = self.article_text(doc)
                if text:
                    if any(
                        marker in text[:160]
                        for marker in ("完成验证后即可继续访问", "当前环境异常，请完成验证")
                    ):
                        raise RuntimeError("weixinmp_verification_required")
                    return dict(text=text, publishedAt=published)
                # An image-only page still needs the background media parser. Never
                # use an empty desktop document as a successful text fallback.
                if (
                    self.find(doc, self.element.AutomationIdProperty, "js_content", visible=False)
                    is not None
                ):
                    empty = dict(text="", publishedAt=published)
            return None

        captured = self.wait(scan, seconds=5)
        if not captured and not empty:
            raise RuntimeError("weixinmp_body_not_rendered")
        return captured or empty

    def read_latest(self, query: str, subject: str, owned_tabs: list, **selection) -> dict:
        """Read one current card and its minute and body, or raise on missing evidence."""
        link = super().read_latest(query, subject, owned_tabs, **selection)
        return {**link, "rendered": self._rendered(link)}


def main() -> int:
    """Run a single v1 latest command. No background, mouse or automatic second attempt."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    rendered = sys.argv[1:2] == ["--rendered"]
    link_only = rendered or sys.argv[1:2] == ["--link-only"]
    args = v1.parse_args(sys.argv[2:] if link_only else sys.argv[1:])
    if args.command != "latest" or not args.no_mouse or sys.platform != "win32":
        return 1
    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        return 1
    reader = None
    try:
        reader_type = RenderedReader if rendered else LinkReader if link_only else SerialReader
        reader = reader_type(no_mouse=True)
        with reader.exclusive():
            result = reader.latest(
                args.account,
                args.subject.strip(),
                article_title=args.article_title,
                expected_url=args.expected_url,
            )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as error:
        if link_only:
            print(
                f"LINK_ERROR {getattr(reader, 'step', 'launch')} {type(error).__name__}",
                file=sys.stderr,
            )
        print((str(error) or type(error).__name__).splitlines()[0], file=sys.stderr)
        return 1
    finally:
        ole.CoUninitialize()


if __name__ == "__main__":
    sys.exit(main())
