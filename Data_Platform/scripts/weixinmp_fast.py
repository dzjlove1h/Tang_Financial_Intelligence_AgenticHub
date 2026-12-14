# /// script
# requires-python = ">=3.12,<3.15"
# dependencies = ["pythonnet==3.2.1"]
# ///
"""Windows worker entry point for the original v1 reader, with bounded UIA polling."""

import ctypes
import json
import sys
import time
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
                day = v1.published_day(label) or day
            elif day and row.IsEnabled and label and label not in ("更多", "查看更多", "查看全部"):
                if wanted is not None and v1.normalized_text(v1.card_title(label)) != wanted:
                    continue
                if best is None or day > best[1]:
                    best = item, day
        return best


class LinkReader(SerialReader):
    """V1 no-mouse discovery only. All full-article readers remain independent."""

    step = "search"

    def read_latest(self, query: str, subject: str, owned_tabs: list, **selection) -> dict:
        """Identify the account and its latest link, or fail before reading any article body."""
        host, cards = self.search(query, reuse_exact=True)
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
            lambda: self.click(card, profile_host),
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


def main() -> int:
    """Run a single v1 latest command. No background, mouse or automatic second attempt."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    link_only = sys.argv[1:2] == ["--link-only"]
    args = v1.parse_args(sys.argv[2:] if link_only else sys.argv[1:])
    if args.command != "latest" or not args.no_mouse or sys.platform != "win32":
        return 1
    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        return 1
    reader = None
    try:
        reader = (LinkReader if link_only else SerialReader)(no_mouse=True)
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
