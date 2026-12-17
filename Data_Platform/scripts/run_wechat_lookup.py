# /// script
# dependencies = ["cramjam==2.15.0"]
# ///
"""Read requested public account identities from the local cache, without launching WeChat."""

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

if __package__:
    from .wechat_locator import ARTICLE_KEY, NATIVE_ID, PROFILE_KEY, lead_key, profile_key
else:
    from wechat_locator import ARTICLE_KEY, NATIVE_ID, PROFILE_KEY, lead_key, profile_key

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tools/WeixinMp-Python-Collector-Verify-Windows-x64/WeixinMp-Windows-x64"


def _command(action, payload=None):
    response = subprocess.run(
        ["docker", "compose", "exec", "-T", "api", "python", "-m", "app.wechat_lookups", action],
        cwd=ROOT,
        capture_output=True,
        check=False,
        timeout=20,
        input=json.dumps(payload).encode() if payload else b"",
    )
    if response.returncode:
        raise RuntimeError("check_compose_and_member_scope")
    return json.loads(response.stdout) if action in ("claim", "watch") else None


def refreshed(pending: list[dict], reader) -> list[dict]:
    """Return only IDs with newer local and server clocks and a valid lead. Never drive the UI."""
    if not pending:
        return []
    try:
        profiles = reader.read_profiles({job["account_name"] for job in pending})
    except (reader.ProfileError, OSError):
        return []
    ready = []
    for job in pending:
        name = job["account_name"]
        try:
            data = profiles[name]
            head = reader.article_head(data)
            newest = max(int(data["TimeNow"]), int(data["updateTime"]) // 1000)
        except (reader.ProfileError, ValueError, TypeError, KeyError):
            continue
        if (
            head.account == name
            and head.identifier == job["external_account_id"]
            and head.observed * 1000 > job["after_ms"]
            and newest <= time.time() + 5
        ):
            ready.append(dict(id=job["id"], uid=head.identifier, observed=head.observed))
    return ready


def _read(name, reader):
    try:
        by_id = bool(NATIVE_ID.fullmatch(name))
        key = None
        if ARTICLE_KEY.fullmatch(name):
            key = lead_key
        elif PROFILE_KEY.fullmatch(name):
            key = partial(profile_key, from_lead=True)
        matches = reader.read_profiles({name}, by_user_name=by_id, article_key=key)
        if name not in matches:
            return {"state": "wechat_not_found"}
        profile = matches[name]
        if not profile:
            return {"state": "wechat_ambiguous"}
        account = profile["AccountInfo"]
        if not key and account["UserName" if by_id else "NickName"] != name:
            return {"state": "wechat_cache_unavailable"}
        stamp = min(int(profile["TimeNow"]), int(profile["updateTime"]) // 1000)
        if max(int(profile["TimeNow"]), int(profile["updateTime"]) // 1000) > time.time() + 5:
            return {"state": "wechat_cache_unavailable"}
        try:
            head = reader.article_head(profile)
        except reader.ProfileError as exc:
            # A stale profile can establish the identity but cannot attest to the latest post.
            if str(exc) != "weixinmp_profile_cache_stale":
                return {"state": "wechat_cache_unavailable"}
            head = None
        if key and (not head or key(head.url) != name):
            return {"state": "wechat_cache_unavailable"}
        return dict(
            state="ok",
            article_key=name if key else None,
            name=account["NickName"],
            uid=account["UserName"],
            observed=stamp,
            published=datetime.fromtimestamp(head.published, UTC).isoformat() if head else None,
            bio=str(account.get("Signature") or "")[:1000],
            avatar=str(account.get("HeadImgUrl") or "")[:2048],
        )
    except (reader.ProfileError, OSError, ValueError, KeyError, TypeError):
        return {"state": "wechat_cache_unavailable"}


def main() -> None:
    """Serve an opted-in member until stopped. Exit on missing dependencies or Compose failures."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(PACKAGE))
    import WeixinMpProfile as reader

    next_scan = 0
    while True:
        try:
            if time.monotonic() >= next_scan:
                batch = _command("watch")
                job = batch["query"]
                ready = refreshed(batch["pending"], reader)
                for i in range(0, len(ready), 100):
                    _command("wake", ready[i : i + 100])
                next_scan = time.monotonic() + 15
            else:
                job = _command("claim")
            if job:
                result = _read(job["account_name"], reader)
                _command("finish", {"id": job["id"], **result})
                print(result["state"], flush=True)
        except subprocess.TimeoutExpired:
            # Never re-submit a result for a lease that may have expired.
            if args.once:
                raise SystemExit("wechat_reader_timeout") from None
            print("wechat_reader_timeout", file=sys.stderr, flush=True)
        if args.once:
            return
        time.sleep(3)


if __name__ == "__main__":
    main()
