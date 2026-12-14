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


def main() -> int:
    """Run a single v1 latest command. No background, mouse or automatic second attempt."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = v1.parse_args(sys.argv[1:])
    if args.command != "latest" or not args.no_mouse or sys.platform != "win32":
        return 1
    ole = ctypes.WinDLL("ole32")
    if ole.CoInitializeEx(None, 2) < 0:
        return 1
    try:
        reader = SerialReader(no_mouse=True)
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
        print((str(error) or type(error).__name__).splitlines()[0], file=sys.stderr)
        return 1
    finally:
        ole.CoUninitialize()


if __name__ == "__main__":
    sys.exit(main())
