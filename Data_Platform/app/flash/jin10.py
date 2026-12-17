"""Read a bounded set of public Jin10 tabs without navigating the main timeline."""

import logging
import re
import time
from collections.abc import Callable
from threading import Event, Lock, Thread

from .adapters import Reader, SourceError
from .models import Options, utc
from .routing import JIN10

LOG = logging.getLogger("flash")
_TABS = ".categories-scroll-container .category-tag"
_PANEL = """() => {
  const names = css => Array.from(document.querySelectorAll(css))
    .filter(e => e.checkVisibility() && e.getClientRects().length)
    .map(e => e.innerText.trim());
  return [names(".classify-item.active"), names(".classify-newest-panel .category-tag.active")];
}"""


def _cards(rows):
    cards = {}
    duplicates = set()
    for row in rows:
        uid = row.get("card_id")
        if not uid or row.get("status") != "active":
            continue
        if uid in cards:
            duplicates.add(uid)
        cards[uid] = row
    return {uid: row for uid, row in cards.items() if uid not in duplicates}


def _same(a, b):
    return all(a.get(k) == b.get(k) for k in ("clock", "title", "body", "important_hint"))


def _snapshot(reader):
    batch = reader.read(snapshot=True)[0]
    reader.ack(batch["seq"])
    return _cards(batch["entries"])


def _click(reader, selector, name):
    element = reader.page.locator(selector).filter(
        has_text=re.compile(r"^\s*" + re.escape(name) + r"\s*$")
    )
    if element.count() != 1 or not element.is_visible():
        return False
    element.click(timeout=4500)
    reader._check()
    return True


def _settled(reader, name, before, stop):
    # The active button can change before the cards. Require a new, stable window.
    previous = None
    for _ in range(10):
        if stop.wait(0.85):
            return {}
        reader._check()
        current = _snapshot(reader)
        # A live tick, a vanished card or one new row at the top can change the ID
        # set even while the old list is still shown under the new button.
        departed = before.keys() - current.keys()
        arrived = current.keys() - before.keys()
        if (
            reader.page.evaluate(_PANEL) != [["分类"], [name]]
            or not departed
            or not arrived
            or (min(len(before), len(current)) >= 4 and len(departed) == len(arrived) == 1)
        ):
            previous = None
            continue
        if current == previous:
            return current
        previous = current
    return {}


def _scan(reader, wanted, stop):
    tab, active = reader.page.evaluate(_PANEL)
    if tab == ["市场快讯"] and not active:
        market = _snapshot(reader)
        if not _click(reader, ".classify .classify-item", "分类"):
            raise SourceError("category_menu")
        reader.page.locator(".classify-newest-panel .category-tag.active").first.wait_for(
            timeout=8000
        )
        tab, active = reader.page.evaluate(_PANEL)
        if len(active) == 1:
            # The first button becomes active while the market feed can still be
            # visible. Discard that transition, then explicitly select this tab last.
            _settled(reader, active[0], market, stop)
    if tab != ["分类"] or len(active) != 1:
        raise SourceError("category_menu")
    labels = {}
    confirmed = 0
    for name in sorted(JIN10, key=lambda n: n == active[0]):
        if stop.is_set():
            return [], 0
        before = _snapshot(reader)
        if active == [name] or not _click(reader, _TABS, name):
            continue
        matches = _settled(reader, name, before, stop)
        active = [name]
        if matches:
            confirmed += 1
        for uid in matches.keys() & wanted.keys():
            if _same(matches[uid], wanted[uid]):
                labels.setdefault(uid, []).append({"name": name})
    return [dict(wanted[k], native_categories=tags) for k, tags in labels.items()], confirmed


class CategoryReader:
    """One dedicated browser per active Jin10 owner. Queue only newly observed public IDs."""

    def __init__(self, options: Options, emit: Callable[[dict], None]):
        self.options = options
        self.emit = emit
        self.error: str | None = None
        self.pending = {}
        self.lock = Lock()
        self.stop = Event()
        self.thread = Thread(target=self._run, name="jin10-categories", daemon=True)

    def offer(self, entries: list[dict]) -> None:
        """Coalesce a spooled market batch, bounded to the newest 512 public cards."""
        cards = _cards(entries)
        if not cards or self.stop.is_set():
            return
        with self.lock:
            self.pending.update(cards)
            while len(self.pending) > 512:
                self.pending.pop(next(iter(self.pending)))
        if self.thread.ident is None:
            self.thread.start()

    def close(self) -> None:
        """Release the category page before relinquishing the platform lease."""
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join()

    def _run(self):
        reader = Reader("jin10", self.options)
        try:
            reader.open()
            reader.page.locator(".jin-flash_list .jin-flash-item.flash").first.wait_for(
                state="visible", timeout=self.options.timeout_seconds * 1000
            )
            next_scan = time.monotonic() + 2
            while not self.stop.wait(0.5):
                reader._check()
                for batch in reader.read():
                    reader.ack(batch["seq"])
                if time.monotonic() < next_scan:
                    continue
                with self.lock:
                    wanted, self.pending = self.pending, {}
                if not wanted:
                    continue
                next_scan = time.monotonic() + self.options.category_interval_seconds
                matches, confirmed = _scan(reader, wanted, self.stop)
                if self.stop.is_set():
                    return
                if not confirmed:
                    raise SourceError("category_unconfirmed")
                LOG.info(
                    "platform=jin10 stage=categories tabs=%s requested=%s matched=%s",
                    confirmed,
                    len(wanted),
                    len(matches),
                )
                if matches:
                    now = utc()
                    self.emit(
                        dict(
                            entries=matches,
                            native_only=True,
                            baseline=False,
                            received_at=now.isoformat(),
                            seen_ms=int(now.timestamp() * 1000),
                        )
                    )
        except Exception as exc:
            if not self.stop.is_set():
                err = reader.error or exc
                self.error = err.reason if isinstance(err, SourceError) else "category_unavailable"
                LOG.warning("platform=jin10 stage=categories reason=%s", self.error)
        finally:
            self.stop.set()
            reader.close()
