"""Read only the local WeChat 4.2.1.52 bizProfile article index. Never open a DB for writing."""

import html
import json
import os
import re
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from WeixinMp import normalized_text
from WeixinMpVerify import check_url, public_article_url, shell_path

CHINA = timezone(timedelta(hours=8))
MAX_BLOCK = 16 * 1024 * 1024
DATA = b"\x00\x01\x01\x01"
BLOB = b"\x00\x01\x01\x03"
STORE = b"\x00\x01\x00\x002\x01\x00"
MAX_AGE = 6 * 3600


class ProfileError(RuntimeError):
    """A safe reason code for an absent, inconsistent or expired local article index."""


def _var(data, pos=0):
    result = 0
    for shift in range(0, 64, 7):
        byte = data[pos]
        pos += 1
        result |= (byte & 127) << shift
        if byte < 128:
            return result, pos
    raise ValueError


def _snappy(data):
    import cramjam

    size, _ = _var(data)
    if size > MAX_BLOCK:
        raise ValueError
    try:
        return bytes(cramjam.snappy.decompress_raw(data))
    except cramjam.DecompressionError as exc:
        raise ValueError from exc


def _block(data, handle):
    offset, pos = _var(handle)
    size, _ = _var(handle, pos)
    if size > MAX_BLOCK or offset + size + 5 > len(data):
        raise ValueError
    block = data[offset : offset + size]
    kind = data[offset + size]
    if kind == 1:
        block = _snappy(block)
    elif kind:
        raise ValueError
    end = len(block) - 4 * (struct.unpack_from("<I", block, len(block) - 4)[0] + 1)
    pos, key = 0, b""
    while pos < end:
        common, pos = _var(block, pos)
        suffix, pos = _var(block, pos)
        length, pos = _var(block, pos)
        if common > len(key) or pos + suffix + length > end:
            raise ValueError
        key = key[:common] + block[pos : pos + suffix]
        pos += suffix
        yield key, block[pos : pos + length]
        pos += length


def _table(data):
    # The footer points to an index block of data-block handles. Keys end in a sequence tag.
    footer = data[-48:]
    if footer[-8:] != bytes.fromhex("57fb808b247547db"):
        raise ValueError
    _, pos = _var(footer)
    _, pos = _var(footer, pos)
    for _, handle in _block(data, footer[pos:]):
        for key, value in _block(data, handle):
            yield key[:-8], int.from_bytes(key[-7:], "little"), value if key[-8] else None


def _batches(data):
    # LevelDB log records may span several 32 KiB physical blocks. Ignore an unfinished tail.
    pending = None
    for base in range(0, len(data), 32768):
        block = data[base : base + 32768]
        pos = 0
        while pos + 7 <= len(block):
            size, kind = struct.unpack_from("<HB", block, pos + 4)
            pos += 7
            if not kind or pos + size > len(block):
                break
            if kind in (1, 2):
                pending = bytearray()
            if pending is None or kind > 4 or len(pending) + size > MAX_BLOCK:
                raise ValueError
            pending.extend(block[pos : pos + size])
            pos += size
            if kind in (1, 4):
                yield bytes(pending)
                pending = None


def _log(data):
    for batch in _batches(data):
        seq, count = struct.unpack_from("<QI", batch)
        pos = 12
        for index in range(count):
            kind = batch[pos]
            size, pos = _var(batch, pos + 1)
            key = batch[pos : pos + size]
            pos += size
            value = None
            if kind == 1:
                size, pos = _var(batch, pos)
                value = batch[pos : pos + size]
                pos += size
            if pos > len(batch) or kind > 1:
                raise ValueError
            yield key, seq + index, value


def _rows(db):
    rows = {}
    for pattern, parse in (("*.ldb", _table), ("*.log", _log)):
        for path in db.glob(pattern):
            if path.stat().st_size > 64 * 1024 * 1024:
                raise ValueError
            for key, seq, value in parse(path.read_bytes()):
                if key.startswith((DATA, BLOB, STORE)) and seq > rows.get(key, (-1,))[0]:
                    rows[key] = seq, value
    if rows.get(STORE, (0, None))[1] != "bizProfile".encode("utf-16be"):
        raise ProfileError("weixinmp_profile_cache_unavailable")
    return {key: value for key, (_, value) in rows.items() if value}


def _profile(db, rows, key):
    raw = rows[key]
    _, pos = _var(raw)
    raw = raw[pos:]
    if raw.startswith(b"\xff\x11\x01"):
        # Blink's external value is stored in the sibling blob tree, not in the WAL.
        meta = rows.get(BLOB + key[4:])
        if not meta or meta[0] != 0:
            raise ValueError
        number, _ = _var(meta, 1)
        path = db.with_suffix(".blob") / "1" / f"{(number >> 8) & 255:02x}" / f"{number:x}"
        size, _ = _var(raw, 3)
        if size > MAX_BLOCK or path.stat().st_size != size:
            raise ValueError
        raw = path.read_bytes()
    if raw.startswith(b"\xff\x11\x02"):
        raw = _snappy(raw[3:])
    prefix = '{"updateTime":'.encode("utf-16le")
    start = raw.index(prefix)
    profile, _ = json.JSONDecoder().raw_decode(raw[start:].decode("utf-16le", errors="ignore"))
    name = profile["AccountInfo"]["UserName"]
    length, pos = _var(key, 5)
    if length * 2 != len(key) - pos or key[pos:].decode("utf-16be") != name:
        raise ValueError
    return profile


def _database():
    root = Path(os.environ["APPDATA"]) / "Tencent/xwechat/radium/web/profiles"
    paths = list(root.glob("multitab_*/IndexedDB/weixin_resourceid_0.indexeddb.leveldb"))
    if len(paths) != 1:
        raise ProfileError("weixinmp_profile_cache_unavailable")
    return paths[0]


def read_profiles(
    accounts: set[str],
    *,
    by_user_name: bool = False,
    article_key: Callable[[str], str | None] | None = None,
) -> dict[str, dict]:
    """Match exact nicknames, native IDs or fresh lead keys. Raise ProfileError on failure."""
    result = {}
    field = "UserName" if by_user_name else "NickName"
    try:
        db = _database()
        rows = _rows(db)
        for key in rows:
            if not key.startswith(DATA + b"\x01"):
                continue
            try:
                item = _profile(db, rows, key)
                name = (
                    article_key(article_head(item).url)
                    if article_key
                    else item["AccountInfo"][field]
                )
            except (OSError, ValueError, KeyError, TypeError, IndexError, ProfileError):
                continue
            if isinstance(name, str) and name in accounts:
                result[name] = {} if name in result else item
    except (OSError, ValueError, KeyError, IndexError, struct.error) as exc:
        raise ProfileError("weixinmp_profile_cache_unavailable") from exc
    return result


def _share_url(value):
    # Keep the public share checksum for the request. Never pass scene/session parameters.
    parsed = urlsplit(html.unescape(value))
    if (
        parsed.scheme not in ("http", "https")
        or parsed.netloc != "mp.weixin.qq.com"
        or parsed.path != "/s"
    ):
        raise ValueError
    allowed = {"__biz", "mid", "idx", "sn", "chksm"}
    pairs = [(k, v) for k, v in parse_qsl(parsed.query) if k in allowed]
    fields = dict(pairs)
    if (
        len(fields) != len(pairs)
        or not fields.keys() >= allowed - {"chksm"}
        or not fields["mid"].isdigit()
        or not fields["idx"].isdigit()
        or not all(re.fullmatch("[A-Za-z0-9_+=/-]+", v) for v in fields.values())
    ):
        raise ValueError
    return "https://mp.weixin.qq.com/s?" + urlencode(pairs, safe="=")


@dataclass(frozen=True)
class Head:
    account: str
    identifier: str
    title: str
    url: str
    published: int
    observed: int
    kind: int = 0
    local_text: str = ""

    def confirm(self, card: str, now: float) -> None:
        """Check that a fresh account update falls inside the observed article timeline."""
        stamp = re.search(r"(\d+)(分钟|小时|天)前更新\s*$", card)
        if stamp is None:
            raise ProfileError("weixinmp_latest_unconfirmed")
        unit = {"分钟": 60, "小时": 3600, "天": 86400}[stamp[2]]
        age = int(stamp[1]) * unit
        # The snapshot must cover even the newest end of the relative-time interval.
        if not age <= now - self.published < age + unit or self.observed < now - age:
            raise ProfileError("weixinmp_profile_cache_stale")

    def fetch(self, *, confirmed: bool) -> dict:
        """Fetch a public article once. Reject a changed author, identifier, title or date."""
        if self.kind == 10 and not confirmed and self.local_text and self.local_text == self.title:
            # A text post has no separate headline in this view. Never use Digest as the body.
            result = self._result(self.local_text.splitlines()[0][:80], self.local_text, False)
            result["bodySource"] = "wechat_profile_original"
            return result
        reply = check_url(self.url, shell_path(), None, include_text=True, profile=True)
        if reply["status"] != "readable":
            raise ProfileError("weixinmp_" + reply["status"])
        # WeChat puts the full text of a short post in the card's Title field.
        expected_field = "text" if self.kind == 10 else "title"
        if normalized_text(reply[expected_field]) != normalized_text(self.title):
            raise ProfileError("weixinmp_title_mismatch")
        if (
            reply.get("publisher") != self.account
            or reply.get("author_id") != self.identifier
            or reply.get("published") != self.published
            or public_article_url(reply.get("original", "")) != public_article_url(self.url)
        ):
            raise ProfileError("weixinmp_article_identity_mismatch")
        return self._result(reply["title"], reply["text"], confirmed)

    def _result(self, title, text, confirmed):
        return dict(
            account=self.account,
            accountId=self.identifier,
            title=title,
            publishedAt=datetime.fromtimestamp(self.published, CHINA).strftime(
                "%Y年%m月%d日 %H:%M"
            ),
            url=self.url,
            text=text,
            bodySource="wechat_public_page",
            discovery="wechat_profile",
            profileObservedAt=datetime.fromtimestamp(self.observed, CHINA).isoformat(),
            freshness="search_update_match" if confirmed else "snapshot_only",
        )


def article_head(profile: dict, now: float | None = None) -> Head:
    """Select the newest lead in the Articles tab. Never substitute a readable older story."""
    if not profile:
        raise ProfileError("weixinmp_account_ambiguous")
    now = time.time() if now is None else now
    try:
        account = profile["AccountInfo"]
        observed = min(int(profile["TimeNow"]), int(profile["updateTime"]) // 1000)
        if not 0 <= now - observed <= MAX_AGE:
            raise ProfileError("weixinmp_profile_cache_stale")
        messages = list(profile.get("ArticleTab", {}).get("MsgList", {}).get("Msg", []))
        # The Articles tab excludes photo posts (8) and short text posts (10).
        for message in profile.get("MsgList", {}).get("Msg", []):
            items = message.get("AppMsg", {}).get("DetailInfo", [])
            if items and items[0].get("ItemShowType") in (8, 10):
                messages.append(message)
        if not messages:
            raise ProfileError("weixinmp_article_card_missing")

        def sent(message):
            return max(int(i["send_time"]) for i in message["AppMsg"]["DetailInfo"])

        head = max(messages, key=sent)
        items = head["AppMsg"]["DetailInfo"]
        lead = next(i for i in items if i["ItemIndex"] == 1)
        published = int(lead["send_time"])
        if not 0 < published <= observed + 5 or not lead["Title"] or lead.get("is_private"):
            raise ValueError
        url = _share_url(lead["ContentUrl"])
        params = dict(parse_qsl(urlsplit(url).query))
        if params["idx"] != "1" or params["mid"] != str(head["AppMsg"]["BaseInfo"]["AppMsgId"]):
            raise ValueError
        return Head(
            account["NickName"],
            account["UserName"],
            lead["Title"],
            url,
            published,
            observed,
            lead.get("ItemShowType", 0),
            lead.get("ori_content", ""),
        )
    except (KeyError, IndexError, ValueError, TypeError, StopIteration) as exc:
        raise ProfileError("weixinmp_article_card_missing") from exc
