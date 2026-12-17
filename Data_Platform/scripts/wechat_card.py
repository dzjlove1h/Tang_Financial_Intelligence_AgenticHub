# /// script
# dependencies = ["cramjam==2.15.0"]
# ///
"""Read one public article card from the local WeChat cache, without desktop or network access."""

import hashlib
import json
import sys
from html import unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit


def cover_key(url: str) -> str | None:
    """Compare only public WeChat image resources, ignoring the requested size and crop."""
    parsed = urlsplit(unescape(url))
    if parsed.scheme not in {"https", "http"} or parsed.hostname not in {
        "mmbiz.qpic.cn",
        "mmbiz.qlogo.cn",
    }:
        return None
    path, _, size = parsed.path.rpartition("/")
    if not size.isdigit() or len(path.rsplit("/", 1)[-1]) < 16:
        return None
    return hashlib.sha256(path.encode()).hexdigest()


def _identity(url: str) -> tuple[str, ...]:
    parsed = urlsplit(unescape(url))
    if parsed.netloc != "mp.weixin.qq.com" or parsed.path != "/s":
        return ()
    pairs = parse_qsl(parsed.query)
    values = dict(pairs)
    fields = ("__biz", "mid", "idx", "sn")
    if any(not values.get(k) or sum(p[0] == k for p in pairs) != 1 for k in fields):
        return ()
    return tuple(values[k] for k in fields)


def card_proof(link: dict, profile: dict) -> dict | None:
    """Return only corroborated public identifiers. Reject ambiguous or unrelated cards."""
    author = profile.get("AccountInfo", {})
    uid = author.get("UserName")
    identity = _identity(link["url"])
    if (
        not uid
        or uid != link["accountId"]
        or author.get("NickName") != link["account"]
        or not identity
        or identity[2] != "1"
    ):
        return None
    found = None
    for tab in (profile.get("ArticleTab", {}), profile):
        for msg in tab.get("MsgList", {}).get("Msg", []):
            group = msg.get("AppMsg", {})
            if str(group.get("BaseInfo", {}).get("AppMsgId")) != identity[1]:
                continue
            for row in group.get("DetailInfo", []):
                if row.get("ItemIndex") != 1 or row.get("is_private"):
                    continue
                if _identity(row.get("ContentUrl") or "") != identity:
                    continue
                proof = dict(
                    account_id=uid,
                    identity=list(identity),
                    title=unescape(row["Title"]),
                    published=int(row["send_time"]),
                    covers=sorted(
                        {
                            digest
                            for field, value in row.items()
                            if field.lower().startswith("coverimgurl")
                            and isinstance(value, str)
                            and (digest := cover_key(value))
                        }
                    ),
                )
                if found and any(found[k] != proof[k] for k in ("published", "title")):
                    return None
                found = proof
    return found


def matches_link(proof: dict, link: dict) -> bool:
    """Bind the cache evidence to the same signed public link and publisher."""
    identity = _identity(link["url"])
    return bool(
        identity
        and identity[2] == "1"
        and proof.get("identity") == list(identity)
        and proof.get("account_id") == link["accountId"]
        and link["accountId"]
    )


def main() -> None:
    """Read one link on stdin. Never return session data or perform a fresh search."""
    package = (
        Path(__file__).resolve().parents[1]
        / "tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64"
    )
    sys.path.insert(0, str(package))
    import WeixinMpProfile as reader

    link = json.loads(sys.stdin.buffer.read(16384))
    uid = link["accountId"]
    try:
        profile = reader.read_profiles({uid}, by_user_name=True).get(uid)
        result = card_proof(link, profile) if profile else None
    except (reader.ProfileError, ValueError, TypeError, KeyError, OSError):
        result = None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
