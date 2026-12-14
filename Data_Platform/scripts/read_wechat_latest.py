# /// script
# dependencies = ["cramjam==2.15.0"]
# ///
"""Read one recently observed public account head without driving the WeChat desktop."""

import json
import sys
import time
from pathlib import Path

PACKAGE = (
    Path(__file__).resolve().parents[1]
    / "tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64"
)


def read_latest(reader, name: str, uid: str, after_ms: int = 0) -> dict:
    """Return a verified original. Raise ProfileError on stale, ambiguous or changing evidence."""

    def current():
        profiles = reader.read_profiles({name})
        if name not in profiles:
            raise reader.ProfileError("weixinmp_account_not_found")
        profile = profiles[name]
        head = reader.article_head(profile)
        if not uid or head.identifier != uid or head.account != name:
            raise reader.ProfileError("weixinmp_article_identity_mismatch")
        if head.observed * 1000 <= after_ms:
            raise reader.ProfileError("weixinmp_profile_cache_stale")
        if max(int(profile["TimeNow"]), int(profile["updateTime"]) // 1000) > time.time() + 5:
            raise reader.ProfileError("weixinmp_latest_unconfirmed")
        return head

    before = current()
    # Force original-page verification even for short posts. No search-card claim.
    article = before.fetch(confirmed=True)
    if not article.get("text", "").strip() or current() != before:
        raise reader.ProfileError("weixinmp_latest_unconfirmed")
    article["freshness"] = "verified_profile_snapshot"
    return article


def main() -> None:
    """Read one name/ID pair on stdin. Emit only a safe error code on failure."""
    sys.path.insert(0, str(PACKAGE))
    import WeixinMpProfile as reader

    request = json.loads(sys.stdin.buffer.read(8192))
    try:
        result = read_latest(
            reader, request["account"], request["external_account_id"], request.get("after_ms", 0)
        )
    except reader.ProfileError as exc:
        print(json.dumps({"error": str(exc)}))
        raise SystemExit(1) from None
    print(json.dumps(result))


if __name__ == "__main__":
    main()
