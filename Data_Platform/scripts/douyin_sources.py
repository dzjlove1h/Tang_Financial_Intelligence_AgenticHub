"""Resolve the active Douyin subscriptions to public author profiles."""

import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

BASE = "https://www.douyin.com"
PROFILE_ID = re.compile(r"MS4w[A-Za-z0-9_-]{8,160}")
FOLLOWED_DOUYIN = """SELECT s.id,coalesce(s.display_label,a.display_name) AS name,
       a.display_name,a.handle,a.home_url,a.external_account_id
    FROM data.sources s JOIN data.source_accounts a ON a.id=s.account_id
    WHERE a.platform='douyin' AND s.business_status='active'
      AND EXISTS(SELECT 1 FROM data.source_subscriptions f WHERE f.source_id=s.id AND f.is_following)"""
INITIAL_FOLLOWS = Path(__file__).resolve().parents[1] / "docs/初始关注文档.json"


@dataclass(frozen=True)
class DouyinSource:
    id: str
    name: str
    profile_id: str
    sample_ids: tuple[str, ...] = ()


def public_profile_id(url: str) -> str | None:
    """Extract a stable ID from an official HTTPS profile URL, or return None."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    prefix, _, profile = parts.path.rstrip("/").rpartition("/")
    if parts.scheme == "https" and parts.netloc == "www.douyin.com" and prefix == "/user":
        if PROFILE_ID.fullmatch(profile):
            return profile
    return None


def resolve_accounts(rows: Iterable[dict]) -> list[DouyinSource]:
    """Use stored profiles and retain the original seed mapping for unique legacy names."""
    rows = list(rows)
    seed = json.loads(INITIAL_FOLLOWS.read_text(encoding="utf-8"))["平台"]["抖音"]["账号"]
    aliases = {a["博主名称"].casefold(): a["公开主页ID"] for a in seed if a.get("公开主页ID")}
    samples = {a.get("公开主页ID"): tuple(a.get("历史作品样本ID", ())) for a in seed}
    legacy = Counter(
        row["display_name"].casefold()
        for row in rows
        if not (row["home_url"] or row["external_account_id"] or row["handle"])
    )
    accounts = []
    for row in rows:
        profile = public_profile_id(row["home_url"] or "")
        if not row["home_url"] and PROFILE_ID.fullmatch(row["external_account_id"] or ""):
            profile = row["external_account_id"]
        if not (row["home_url"] or row["external_account_id"] or row["handle"]):
            original = row["display_name"].casefold()
            if legacy[original] == 1:
                profile = aliases.get(original)
        if profile:
            accounts.append(DouyinSource(row["id"], row["name"], profile, samples.get(profile, ())))
    return accounts
