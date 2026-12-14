"""Local-only selectors shared by the public account API and Windows profile reader."""

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

NATIVE_ID = re.compile(r"gh_[A-Za-z0-9_-]{1,97}")
ARTICLE_KEY = re.compile(r"lead:[0-9a-f]{64}")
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
