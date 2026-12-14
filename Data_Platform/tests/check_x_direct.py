"""Direct X page fixtures. Run in the Linux API image using python -m unittest tests.check_x_direct."""

import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from app.reading import media_block
from scripts import x_direct as direct
from scripts import x_persistence as store
from scripts.archive_x_media import attachments

KEY = "2131425756920304017"
OLDER = "1989180617641353515"
PROFILE = direct.Profile("Alice", "42", "Alice 🌱", KEY)
URL = PROFILE.url + "/status/" + KEY
VIDEO = "https://video.twimg.com/amplify_video/123/vid/720/movie.mp4?tag=29"
POSTER = "https://pbs.twimg.com/amplify_video_thumb/123/img/frame.jpg"
PHOTO = "https://pbs.twimg.com/media/photo.jpg"


def render(**fields):
    data = json.dumps(json.dumps({"data": fields}, separators=(",", ":")))
    return '<script nonce="x">$R[6]={kind:0,value:' + data + "}</script>"


def tweet(key=KEY, author_id="42", **fields):
    return {
        "rest_id": key,
        "__typename": "Tweet",
        "core": {
            "user_results": {
                "result": {
                    "core": {"name": "Alice 🌱", "screen_name": "Alice"},
                    "rest_id": author_id,
                }
            }
        },
        "details": {
            "full_text": "hello https://t.co/x",
            "display_text_range": [0, 5],
            "created_at_ms": 1797006475000,
        },
        "media_entities2": [],
        **fields,
    }


def entry(t):
    return {
        "entry_id": "tweet-" + t["rest_id"],
        "content": {
            "__typename": "TimelineTimelineItem",
            "content": {"tweet_results": {"result": t}},
        },
    }


def homepage(regular, pin=None, protected=False):
    info = {
        "rest_id": "42",
        "core": {"screen_name": "Alice", "name": "Alice 🌱"},
        "privacy": {"protected": protected},
    }
    instructions = [{"__typename": "TimelineAddEntries", "entries": [entry(t) for t in regular]}]
    if pin:
        instructions.insert(0, {"__typename": "TimelinePinEntry", "entry": entry(pin)})
    timeline = {"timeline": {"instructions": instructions}}
    return render(user_result_by_screen_name={"result": info}) + render(
        user_result_by_screen_name={"result": {"profile_user_originals_timeline": timeline}}
    )


def original(t):
    with patch.object(
        direct, "_read", return_value=render(tweet_result_by_rest_id={"result": t})
    ) as fetch:
        row = direct.detail(PROFILE)
        fetch.assert_called_once_with("Alice", KEY)
        return row


def movie(allowed=True):
    return {
        "type": "video",
        "media_url_https": POSTER,
        "expanded_url": URL + "/video/2",
        "allow_download_status": {"allow_download": allowed},
        "video_info": {
            "variants": [
                {"content_type": "application/x-mpegURL", "url": "https://other.example/x.m3u8"},
                {"content_type": "video/mp4", "url": VIDEO.replace("720", "480"), "bitrate": 50},
                {"content_type": "video/mp4", "url": VIDEO, "bitrate": 75},
            ]
        },
    }


class DirectXTests(unittest.TestCase):
    def test_only_send_an_explicit_session_to_the_direct_page(self):
        html = homepage([tweet()]).encode()
        with (
            patch.dict(direct.os.environ, {"DP_X_COOKIE": "session=sample"}),
            patch.object(direct, "build_opener") as opener,
        ):
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_content_type.return_value = "text/html"
            response.read.return_value = html
            self.assertEqual(direct.profile("alice"), PROFILE)
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, "https://x.com/alice")
            self.assertEqual(request.get_header("Cookie"), "session=sample")
            with self.assertRaises(direct.PageError):
                direct.profile("//bad.example")
            opener.return_value.open.assert_called_once()

    def test_protected_profile_keeps_name_and_skips_content(self):
        with patch.object(direct, "_read", return_value=homepage([], protected=True)):
            account = direct.profile("Alice")
        self.assertEqual(account.name, PROFILE.name)
        with (
            patch.object(direct, "_read") as read,
            self.assertRaisesRegex(direct.PageError, "x_profile_protected"),
        ):
            direct.detail(account)
        read.assert_not_called()

    def test_old_preview_does_not_block_latest_but_new_preview_prevents_fallback(self):
        for key in [OLDER, str(int(KEY) + 10)]:
            preview = tweet(key)
            preview["__typename"] = "TweetPreviewDisplay"
            with patch.object(direct, "_read", return_value=homepage([preview, tweet()])):
                if key == OLDER:
                    self.assertEqual(direct.profile("alice"), PROFILE)
                else:
                    with self.assertRaisesRegex(direct.PageError, "x_post_unavailable"):
                        direct.profile("alice")

    def test_ordering_across_pin_originals_repost_and_reply(self):
        repost = tweet(str(int(KEY) + 5), legacy={"retweeted_status_result": {"result": tweet()}})
        reply = tweet(str(int(KEY) + 7), legacy={"in_reply_to_status_id_str": "15"})
        for html in (
            homepage([repost, tweet(), reply], tweet(OLDER)),
            homepage([tweet(OLDER)], tweet()),
        ):
            with patch.object(direct, "_read", return_value=html):
                self.assertEqual(direct.profile("alice"), PROFILE)

    def test_block_profile_mismatch_not_found_unreadable_and_protected(self):
        with patch.object(direct, "_read", return_value=homepage([], protected=True)):
            account = direct.profile("alice")
            self.assertEqual(account.unavailable, "x_profile_protected")
            self.assertIsNone(account.latest)
        with patch.object(direct, "_read", return_value=homepage([tweet()])):
            with self.assertRaisesRegex(direct.PageError, "x_profile_mismatch"):
                direct.profile("Mallory")
        with patch.object(direct, "_read", return_value="<html>not a timeline</html>"):
            with self.assertRaisesRegex(direct.PageError, "x_profile_unavailable"):
                direct.profile("alice")
        for status, code, retry in [
            (404, "x_profile_not_found", False),
            (429, "x_http_429", True),
            (503, "x_http_503", True),
            (302, "x_unexpected_redirect", False),
        ]:
            with patch.object(direct, "build_opener") as opener:
                opener.return_value.open.side_effect = HTTPError("url", status, "", {}, None)
                with self.assertRaisesRegex(direct.PageError, code) as caught:
                    direct.profile("alice")
                self.assertEqual(caught.exception.retryable, retry)
                self.assertEqual(opener.return_value.open.call_count, 1)
        with self.assertRaisesRegex(direct.PageError, "x_source_handle_required"):
            direct.profile("bad/path")

    def test_wrong_tweet_or_stable_id_is_rejected(self):
        for t, code in [
            (tweet(OLDER), "x_post_mismatch"),
            (tweet(author_id="57"), "x_author_mismatch"),
        ]:
            with self.assertRaisesRegex(direct.PageError, code):
                original(t)
        cur = MagicMock()
        source = {"org_id": "o", "id": "s", "handle": "alice", "account_id": "a"}
        cur.fetchone.return_value = {**source, "external_account_id": "57"}
        with self.assertRaisesRegex(ValueError, "x_account_id_changed"):
            store.sync_profile(cur, source, PROFILE)
        self.assertEqual(cur.execute.call_count, 1)

    def test_original_only_long_note_and_expanded_link(self):
        note = {
            "text": 'line "one"\n🌱 https://t.co/abc',
            "entity_set": {
                "urls": [{"url": "https://t.co/abc", "expanded_url": "https://example.org/story"}]
            },
        }
        row = original(
            tweet(
                note_tweet={"note_tweet_results": {"result": note}},
                quoted_tweet_results={"result": tweet(media_entities2=[movie()])},
            )
        )
        self.assertEqual(row["assets"], [])
        self.assertEqual(row["detail_text"], 'line "one"\n🌱 https://example.org/story')
        self.assertEqual(original(tweet())["detail_text"], "hello")
        post = store.normalize(row, [row])
        self.assertEqual((post.author_id, post.time_source), ("42", "x"))

    def test_first_mixed_photo_video_and_separate_poster(self):
        image = {"type": "photo", "expanded_url": URL + "/video/1", "media_url_https": PHOTO}
        row = original(tweet(media_entities2=[image, movie()]))
        self.assertEqual(
            attachments(row),
            [("image", "image", PHOTO), ("video", "video", VIDEO), ("poster", "image", POSTER)],
        )
        with self.assertRaisesRegex(direct.PageError, "x_media_identity_mismatch"):
            original(
                tweet(
                    media_entities2=[
                        {**image, "expanded_url": URL.replace("Alice", "Bob") + "/photo/1"}
                    ]
                )
            )
        with self.assertRaisesRegex(direct.PageError, "x_missing_mp4"):
            original(tweet(media_entities2=[{**movie(), "video_info": {"variants": []}}]))

    def test_player_never_archived_or_returned_as_a_local_file(self):
        row = original(tweet(media_entities2=[movie(False)]))
        self.assertEqual(
            attachments(row), [("player", "video", VIDEO), ("poster", "image", POSTER)]
        )
        asset = {
            "kind": "video",
            "status": "reference",
            "media_type": "video/mp4",
            "presentation": {"role": "player"},
            "id": "47f84764-5b02-47dd-8530-60cb91cf1bf6",
            "x_player": VIDEO,
        }
        block = media_block(asset)
        self.assertIsNone(block.url)
        self.assertEqual(block.playback_url, VIDEO)
        for other in (
            VIDEO.replace("video.twimg.com", "video.twimg.com.example.com"),
            VIDEO + "&token=secret",
            "javascript:invalid",
        ):
            self.assertNotIn("playback_url", media_block({**asset, "x_player": other}).model_dump())

    def test_card_cover_is_separate_from_gallery(self):
        cover = "https://pbs.twimg.com/card_img/123/original?format=jpg"
        bindings = [
            {
                "key": "summary_photo_image",
                "value": {"image_value": {"url": cover, "width": 960, "height": 480}},
            }
        ]
        row = original(tweet(card={"legacy": {"binding_values": bindings}}))
        self.assertEqual(attachments(row), [("cover", "image", cover)])

    def test_migrate_a_legacy_version_once_only_if_visible(self):
        cur = MagicMock()
        prior = {
            "status": "active",
            "body_erased_at": None,
            "visible": True,
            "external_content_id": KEY,
            "incomplete": False,
            "legacy": True,
        }
        cur.fetchone.return_value = prior
        self.assertTrue(store.needs_intake(cur, "source", KEY))
        for change in (
            {"legacy": False},
            {"status": "deleted"},
            {"visible": False},
            {"body_erased_at": "date"},
        ):
            cur.fetchone.return_value = {**prior, **change}
            self.assertFalse(store.needs_intake(cur, "source", KEY))
