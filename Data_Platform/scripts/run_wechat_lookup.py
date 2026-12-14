# /// script
# dependencies = ["cramjam==2.15.0"]
# ///
"""Read requested public account identities from the local cache, without launching WeChat."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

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
    return json.loads(response.stdout) if action == "claim" else None


def _read(name, reader):
    try:
        matches = reader.read_profiles({name})
        if name not in matches:
            return {"state": "wechat_not_found"}
        profile = matches[name]
        if not profile:
            return {"state": "wechat_ambiguous"}
        account = profile["AccountInfo"]
        stamp = min(int(profile["TimeNow"]), int(profile["updateTime"]) // 1000)
        return dict(
            state="ok",
            name=account["NickName"],
            uid=account["UserName"],
            observed=stamp,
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

    while True:
        try:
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
