"""Local-only selectors shared by the public account API and Windows profile reader."""

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

NATIVE_ID = re.compile(r"gh_[A-Za-z0-9_-]{1,97}")
ARTICLE_KEY = re.compile(r"lead:[0-9a-f]{64}")
PROFILE_KEY = re.compile(r"home:[0-9a-f]{64}")
NATIVE_PAGE = "weixin://resourceid/SubscriptionProfile/profile.html"
_FIELDS = {"__biz", "mid", "idx", "sn"}


def lead_key(url: str) -> str | None:
    """Hash a public lead locator. Return None on incomplete, duplicate or non-lead inputs."""
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.netloc != "mp.weixin.qq.com"
            or parts.path not in ("/s", "/s/index.html")
            or "\\" in url
        ):
            return None
        pairs = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True, max_num_fields=100)
            if k in _FIELDS
        ]
    except ValueError:
        return None
    fields = dict(pairs)
    if (
        fields.keys() != _FIELDS
        or len(pairs) != len(fields)
        or fields["idx"] != "1"
        or not re.fullmatch("[0-9]+", fields["mid"])
        or not all(re.fullmatch("[A-Za-z0-9_+=/-]+", v) for v in fields.values())
    ):
        return None
    return "lead:" + hashlib.sha256(urlencode(sorted(pairs)).encode("ascii")).hexdigest()


def native_profile(value: str) -> tuple[str, str] | None:
    """Read an exact WeChat client profile locator. Never invoke a protocol handler."""
    if value.partition("?")[0] != NATIVE_PAGE or "\\" in value or not value.isprintable():
        return None
    try:
        fields = [
            (k, v)
            for k, v in parse_qsl(urlsplit(value).query, keep_blank_values=True, max_num_fields=50)
            if k in ("userName", "showName")
        ]
    except ValueError:
        return None
    uid = dict(fields).get("userName", "")
    name = dict(fields).get("showName", "")
    if (
        len(fields) != 2
        or not NATIVE_ID.fullmatch(uid)
        or not name.strip()
        or not name.isprintable()
    ):
        return None
    return uid, name


def profile_key(url: str, *, from_lead: bool = False) -> str | None:
    """Match one official home locator to the publisher of a validated local lead, or None."""
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != "mp.weixin.qq.com" or "\\" in url:
            return None
        if from_lead:
            if not lead_key(url):
                return None
        elif parts.path != "/mp/profile_ext":
            return None
        pairs = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=100)
    except ValueError:
        return None
    if not from_lead and [v for k, v in pairs if k == "action"] != ["home"]:
        return None
    publishers = [v for k, v in pairs if k == "__biz"]
    if len(publishers) != 1 or not re.fullmatch(r"[A-Za-z0-9_+=/-]{3,128}", publishers[0]):
        return None
    return "home:" + hashlib.sha256(publishers[0].encode("ascii")).hexdigest()
