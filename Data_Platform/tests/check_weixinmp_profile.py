"""No live WeChat or web access in these tests."""

import hashlib
import json
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.collect_weixinmp import PACKAGES
from scripts.read_wechat_latest import read_latest
from scripts.run_collectors import command_for, failure
from scripts.run_wechat_lookup import _read, refreshed
from scripts.wechat_locator import lead_key

PACKAGE = PACKAGES["weixinmp_v2"]
with patch.object(sys, "path", [str(PACKAGE), *sys.path]):
    import WeixinMpBackground as cli
    import WeixinMpProfile as profile
    import WeixinMpRendered as rendered
    import WeixinMpVerify as verify

NAME = "示例"
NOW = 100000
URL = "http://mp.weixin.qq.com/s?__biz=abc==&mid=123&idx=1&sn=xyz&chksm=123&sessionid=private"


def message(when, kind=0):
    return {
        "AppMsg": {
            "BaseInfo": {"AppMsgId": 123},
            "DetailInfo": [
                dict(
                    ItemIndex=1,
                    Title="标题",
                    send_time=when,
                    ItemShowType=kind,
                    ContentUrl=URL,
                    ori_content="标题",
                )
            ],
        }
    }


def local():
    return {
        "AccountInfo": {"NickName": NAME, "UserName": "gh_one"},
        "TimeNow": NOW - 100,
        "updateTime": (NOW - 100) * 1000,
        "ArticleTab": {"MsgList": {"Msg": [message(NOW - 10000), message(NOW - 8000)]}},
    }


class ProfileTests(unittest.TestCase):
    def test_public_locator_matches_only_one_fresh_lead_without_loading_the_article(self):
        key = lead_key(URL.replace("http:", "https:"))
        self.assertIsNotNone(key)
        self.assertEqual(
            key, lead_key("https://mp.weixin.qq.com/s?sn=xyz&mid=123&idx=1&__biz=abc==")
        )
        self.assertNotIn("private", key)
        first = local()
        rows = {profile.DATA + b"\x01first": first}
        with (
            patch.object(profile, "_database"),
            patch.object(profile, "_rows", return_value=rows),
            patch.object(profile, "_profile", side_effect=lambda db, data, k: data[k]),
            patch.object(profile.Head, "fetch", side_effect=AssertionError("unexpected read")),
            patch("time.time", return_value=NOW),
        ):
            self.assertEqual(_read(key, profile)["uid"], "gh_one")
            self.assertEqual(_read("lead:" + "0" * 64, profile)["state"], "wechat_not_found")
            first["TimeNow"] = NOW - 21601
            self.assertEqual(_read(key, profile)["state"], "wechat_not_found")
            rows[profile.DATA + b"\x01second"] = local()
            first["TimeNow"] = NOW - 100
            self.assertEqual(_read(key, profile)["state"], "wechat_ambiguous")

    def test_exact_original_id_resolves_the_real_name_but_never_a_matching_nickname(self):
        first = local()
        second = dict(local(), AccountInfo={"NickName": "gh_one", "UserName": "gh_two"})
        rows = {profile.DATA + b"\x01" + bytes([i]): v for i, v in enumerate([first, second])}
        with (
            patch.object(profile, "_database"),
            patch.object(profile, "_rows", return_value=rows),
            patch.object(profile, "_profile", side_effect=lambda db, data, k: data[k]),
            patch("time.time", return_value=NOW),
        ):
            self.assertEqual(profile.read_profiles({"gh_one"}), {"gh_one": second})
            result = _read("gh_one", profile)
            self.assertEqual((result["name"], result["uid"]), (NAME, "gh_one"))
            self.assertEqual(result, _read(NAME, profile))
            self.assertEqual(_read("gh_notfound", profile)["state"], "wechat_not_found")
            first["TimeNow"] = NOW - 21601
            self.assertIsNone(_read("gh_one", profile)["published"])
            rows[profile.DATA + b"\x01dup"] = first
            self.assertEqual(_read("gh_one", profile)["state"], "wechat_ambiguous")

    def test_ambiguous_cache_never_yields_a_candidate(self):
        with patch.object(profile, "read_profiles", return_value={NAME: None}):
            self.assertEqual(_read(NAME, profile), {"state": "wechat_ambiguous"})

    def test_candidate_reports_verified_time_and_keeps_only_identity_when_stale(self):
        row = local()
        with (
            patch.object(profile, "read_profiles", return_value={NAME: row}),
            patch("time.time", return_value=NOW),
        ):
            fresh = _read(NAME, profile)
            self.assertEqual(fresh["uid"], "gh_one")
            self.assertEqual(fresh["published"], "1970-01-02T01:33:20+00:00")
            row["TimeNow"] = NOW - 21601
            stale = _read(NAME, profile)
            self.assertEqual(stale["uid"], fresh["uid"])
            self.assertIsNone(stale["published"])
            row["TimeNow"] = NOW + 60
            self.assertEqual(_read(NAME, profile)["state"], "wechat_cache_unavailable")
            item = dict(id="j", account_name=NAME, external_account_id="gh_one", after_ms=0)
            self.assertEqual(refreshed([item], profile), [])

    def test_follow_scope_never_dispatches_desktop_on_failure(self):
        cmd = command_for(
            dict(platform="wechat", source_id="s", collector_type="weixinmp_v2", follow_flow=True),
            Path("."),
            "unused",
        )
        self.assertIn("--profile-only", cmd)
        self.assertNotIn("--run-weixinmp", cmd)

    def test_refresh_requires_both_clocks_and_same_identity(self):
        ok = dict(
            account_name=NAME, external_account_id="gh_one", id="j", after_ms=(NOW - 102) * 1000
        )
        row = local()
        with (
            patch.object(profile, "read_profiles", return_value={NAME: row}),
            patch("time.time", return_value=NOW),
        ):
            self.assertEqual(
                [
                    r["id"]
                    for r in refreshed(
                        [
                            ok,
                            dict(ok, external_account_id="gh_other"),
                            dict(ok, after_ms=NOW * 1000),
                        ],
                        profile,
                    )
                ],
                ["j"],
            )
            for field in ("TimeNow", "updateTime"):
                row[field] = 1
                self.assertFalse(refreshed([ok], profile))
                row.update(local())

    def test_profile_only_rechecks_head_and_never_uses_stale_or_swapped_data(self):
        old = local()
        changed = local()
        changed["ArticleTab"]["MsgList"]["Msg"].append(message(NOW - 400))
        with (
            patch.object(profile, "read_profiles", return_value={NAME: old}) as read,
            patch("time.time", return_value=NOW),
            patch.object(
                profile.Head,
                "fetch",
                side_effect=lambda *, confirmed: {"text": "正文"} if confirmed else {},
            ) as fetch,
        ):
            self.assertEqual(
                read_latest(profile, NAME, "gh_one")["freshness"], "verified_profile_snapshot"
            )
            fetch.assert_called_once_with(confirmed=True)
            with self.assertRaisesRegex(profile.ProfileError, "identity_mismatch"):
                read_latest(profile, NAME, "gh_other")
            read.side_effect = [{NAME: old}, {NAME: changed}]
            with self.assertRaisesRegex(profile.ProfileError, "latest_unconfirmed"):
                read_latest(profile, NAME, "gh_one")
            read.side_effect = [{NAME: dict(old, TimeNow=1)}]
            with self.assertRaisesRegex(profile.ProfileError, "cache_stale"):
                read_latest(profile, NAME, "gh_one")
            self.assertEqual(fetch.call_count, 2)

    def test_original_commands_are_byte_identical(self):
        hashes = {
            "WeixinMp.py": "0c2b64e0be8ce861b9f07b57c65d30756316ecebfd0ec2d4ec67fbc2040eafd5",
            "WeixinMp-Python.exe": "9a01f0a5f93107bad4c64a5c0e2e24f427f2afe5c829911266d1cfa2623f11f1",
        }
        for name, digest in hashes.items():
            self.assertEqual(hashlib.sha256((PACKAGE / name).read_bytes()).hexdigest(), digest)
        self.assertNotEqual(
            (PACKAGE / "WeixinMp-Background.exe").read_bytes(),
            (PACKAGE / "WeixinMp-Python.exe").read_bytes(),
        )

    def test_no_submit_under_background(self):
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            cli.parse_args(["latest", NAME, "--background", "--submit-search"])
        for cmd in ("latest", "search"):
            args = cli.parse_args([cmd, NAME])
            self.assertFalse(args.submit_search)
            with patch.object(rendered, "SearchControls") as controls:
                controls.return_value.locate.return_value = (
                    Mock(),
                    rendered.SEARCH + "?query=other",
                )
                self.assertEqual(rendered.search(Mock(), Mock(), NAME), [])
                controls.return_value.submit.assert_not_called()

    def test_passive_capture_cannot_silently_promote_snapshot(self):
        a = Mock()
        with (
            patch.object(rendered, "WindowMonitor"),
            patch.object(rendered, "search", return_value=[]),
            patch.object(rendered, "_documents", return_value=[]),
            patch.object(rendered, "read_profiles", return_value={NAME: local()}),
            patch.object(profile.time, "time", return_value=NOW),
            patch.object(profile.Head, "fetch") as fetch,
        ):
            with self.assertRaisesRegex(RuntimeError, "latest_unconfirmed"):
                rendered.run(a, cli.parse_args(["latest", NAME, "--background"]))
            fetch.assert_not_called()
            rendered.run(a, cli.parse_args(["snapshot", NAME]))
            fetch.assert_called_once_with(confirmed=False)

    def test_snapshot_ties_public_url_to_lead_and_drops_session_data(self):
        head = profile.article_head(local(), NOW)
        self.assertEqual(head.published, NOW - 8000)
        self.assertEqual(head.url, URL.replace("http:", "https:").split("&sessionid")[0])
        for invalid in (
            URL + "&idx=2",
            URL.replace(".com/", ".com.attacker/"),
            URL.replace("&sn=", "&x="),
        ):
            with self.assertRaises(ValueError):
                profile._share_url(invalid)
        self.assertRaisesRegex(
            profile.ProfileError, "cache_stale", profile.article_head, local(), NOW + 21600
        )

    def test_newest_lead_missing_does_not_promote_an_old_article(self):
        item = local()
        item["ArticleTab"]["MsgList"]["Msg"][1]["AppMsg"]["DetailInfo"][0]["ItemIndex"] = 2
        with self.assertRaisesRegex(RuntimeError, "article_card_missing"):
            profile.article_head(item, NOW)

    def test_match_must_cover_time_interval(self):
        head = profile.article_head(local(), NOW)
        head.confirm("示例 2小时前更新", NOW)
        for bad in ("示例", "示例 5小时前更新", "示例 1小时前更新"):
            with self.assertRaises(profile.ProfileError):
                head.confirm(bad, NOW)
        old = local()
        old["TimeNow"] = NOW - 7900
        with self.assertRaisesRegex(profile.ProfileError, "cache_stale"):
            profile.article_head(old, NOW).confirm("示例 2小时前更新", NOW)

    def test_short_post_keeps_the_original_without_using_digest(self):
        item = local()
        item["MsgList"] = {"Msg": [message(NOW - 101, 10)]}
        head = profile.article_head(item, NOW)
        with patch.object(profile, "check_url") as http:
            result = head.fetch(confirmed=False)
            http.assert_not_called()
        self.assertEqual(result["text"], "标题")
        self.assertEqual(result["bodySource"], "wechat_profile_original")

    def test_author_title_timestamp_and_url_must_agree(self):
        head = profile.article_head(local(), NOW)
        reply = dict(
            status="readable",
            title="标题",
            text="正文",
            author_id=head.identifier,
            publisher=NAME,
            original=head.url,
            published=head.published,
        )
        with patch.object(profile, "shell_path"), patch.object(profile, "check_url") as http:
            http.return_value = reply
            self.assertEqual(head.fetch(confirmed=True)["text"], "正文")
            for change in (
                {"title": "旧文"},
                {"publisher": "别的号"},
                {"author_id": "other"},
                {"original": head.url.replace("123", "124")},
                {"published": 0},
                {"status": "verification_required"},
            ):
                http.return_value = reply | change
                with self.assertRaises(profile.ProfileError):
                    head.fetch(confirmed=True)

    def test_photo_post_no_script_execution(self):
        fields = verify._post_fields(
            """<meta property="og:title" content="标题">
            user_name: 'gh_test',
            nick_name: '作者',
            content_noencode: '正文\\x0a下段',
            create_timestamp: '100',
            """
        )
        self.assertEqual(fields["text"], "正文\n下段")
        self.assertEqual(fields["publisher"], "作者")

    def test_split_log_and_incomplete_tail(self):
        def record(kind, payload):
            return struct.pack("<IHB", 0, len(payload), kind) + payload

        payload = struct.pack("<QI", 8, 2) + b"\x01\x01k\x01v\x00\x01x"
        self.assertEqual(list(profile._log(record(1, payload))), [(b"k", 8, b"v"), (b"x", 9, None)])
        first = record(2, b"a" * (32768 - 7))
        self.assertEqual(list(profile._batches(first)), [])
        self.assertEqual(list(profile._batches(first + record(4, b"b"))), [first[7:] + b"b"])

    def test_matching_index_identifier_required(self):
        key = profile.DATA + b"\x01\x06" + "gh_one".encode("utf-16be")
        content = json.dumps({"updateTime": 1000, "AccountInfo": {"UserName": "gh_one"}})
        rows = {key: b"\x01" + content.encode("utf-16le")}
        self.assertEqual(profile._profile(Path(), rows, key)["updateTime"], 1000)
        with self.assertRaises(ValueError):
            profile._profile(Path(), {key + b"x": rows[key]}, key + b"x")

    def test_mismatch_stops_automatic_retries(self):
        for reason in ("latest_unconfirmed", "profile_cache_stale", "article_identity_mismatch"):
            self.assertFalse(failure("discovery", "weixinmp_" + reason)["retryable"])


if __name__ == "__main__":
    unittest.main()
