"""X latest-only contract. Run in the Linux API image with the repository mounted."""

import hashlib
import io
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from botocore.response import StreamingBody

from app.x_archive import ARCHIVE_BUCKET
from scripts import collect_x_incremental as worker
from scripts import x_persistence as store
from scripts.x_direct import PageError, Profile
from scripts.x_offmedian import matching_quote, profile_posts

KEY = "2131425756920304017"
OLDER = "1989180617641353515"
TIME = "2026-12-11T16:27:55.000Z"
URL = f"https://x.com/Alice/status/{KEY}"
PHOTO = (
    'type:"photo",previewUrl:"https://pbs.twimg.com/media/img.jpg",expandedUrl:"'
    + URL
    + '/photo/1"'
)
VIDEO = 'type:"video",previewUrl:"https://pbs.twimg.com/amplify_video_thumb/234/img/frame.jpg",playbackUrl:"https://video.twimg.com/amplify_video/234/vid/file.mp4"'


def page(media="[]", text="original", extra="", url=URL):
    return (
        '<script data-tsr-stream-part="">$_TSR.router=($R=>($R[20]={id:"'
        + KEY
        + '",authorHandle:"Alice",url:"'
        + url
        + '",publishedAt:"'
        + TIME
        + '",format:"original",text:'
        + json.dumps(text)
        + ',translatedText:{en:"translated"},'
        + "media:$R[21]="
        + media
        + ',quotedPost:$R[23]={authorHandle:"Bob",text:"other",url:"https://x.com/Bob/status/'
        + OLDER
        + '",media:[]}'
        + extra
        + "}))</script>"
    )


def parse(html):
    return profile_posts(html, "alice")[KEY]


class LatestXTests(unittest.TestCase):
    def test_browser_evidence_never_overrides_author_or_public_latest(self):
        with (
            patch.object(worker, "database") as db,
            patch.object(worker, "profile", return_value=Profile("alice", "123", "Alice", KEY)),
            patch.object(worker, "sync_profile") as bind,
            patch.object(worker, "needs_intake", return_value=False),
            patch.object(worker, "detail") as detail,
        ):
            source = {"handle": "alice", "external_account_id": "123"}
            db.return_value.__enter__.return_value.fetchone.return_value = source
            result = worker.collect_source(uuid4(), Path("."), visible_latest=OLDER)
            self.assertEqual(result["errors"][0]["reason"], "x_latest_mismatch")
            source["external_account_id"] = "456"
            result = worker.collect_source(uuid4(), Path("."), visible_latest=KEY)
            self.assertEqual(result["errors"][0]["reason"], "x_account_id_changed")
            bind.assert_not_called()
            source["external_account_id"] = "123"
            result = worker.collect_source(uuid4(), Path("."), visible_latest=KEY)
            self.assertEqual(result["state"], "unchanged")
            detail.assert_not_called()

    def test_main_body_nested_quote_and_escaped_content(self):
        body = 'price $12 "hello" \n media:[] { example }'
        row = parse(page("[{" + PHOTO + "}]", body))
        post = store.normalize(row, [row])
        self.assertEqual(post.body, body)
        self.assertEqual([a["role"] for a in post.assets], ["image"])
        self.assertEqual(post.time_source, "index")
        self.assertFalse(profile_posts(page(), "Bob"))
        self.assertEqual(
            parse(page(url=URL.replace("Alice", "Bob")))["error"], "x_identity_mismatch"
        )

    def test_corroboration_requires_link_author_and_same_text(self):
        obs = {"post_id": OLDER, "handle": "Bob", "public_text": "other"}
        self.assertEqual(matching_quote(page(), obs)["detail_text"], "other")
        for change in ({"handle": "Alice"}, {"post_id": KEY}, {"public_text": "different"}):
            self.assertIsNone(matching_quote(page(), {**obs, **change}))

    def test_gallery_movie_and_separate_poster_in_input_order(self):
        row = parse(page("[{" + PHOTO + '},{id:"' + KEY + ':2",' + VIDEO + "}]", ""))
        post = store.normalize(row, [row])
        self.assertEqual(post.body, "")
        self.assertEqual([x["role"] for x in post.assets], ["image", "video", "poster"])
        with self.assertRaisesRegex(ValueError, "empty_x_post"):
            store.normalize(parse(page(text="")), [])

    def test_shared_video_provenance_and_poster_identity(self):
        origin = "https://x.com/Bob/status/" + OLDER
        media = '[{id:"234",' + VIDEO + ',expandedUrl:"' + origin + '/video/1"}]'
        row = parse(page(media))
        post = store.normalize(row, [row])
        self.assertEqual([a["attribution"] for a in post.assets], [origin, origin])
        for broken in (
            media.replace("thumb/234", "thumb/567"),
            media.replace("Bob/status/" + OLDER, "Bob/status/" + KEY),
            media.replace('id:"234"', 'id:"567"'),
        ):
            self.assertEqual(parse(page(broken))["error"], "x_media_identity_mismatch")
        self.assertEqual(
            parse(page('[{id:"' + OLDER + ':1",' + VIDEO + "}]"))["error"],
            "x_media_identity_mismatch",
        )

    def test_id_time_is_verified_never_collection_time(self):
        stamp, origin = store.publication(KEY, [])
        self.assertEqual(origin, "snowflake")
        self.assertEqual(stamp.isoformat(timespec="seconds"), "2026-12-11T16:27:55+00:00")
        for bad in ("2022-02-01T00:00:00Z", "2026-12-11"):
            with self.assertRaisesRegex(ValueError, "x_timestamp_mismatch"):
                store.publication(KEY, [{"published_at": bad}])
        with self.assertRaises(ValueError):
            store.publication("0", [])

    def test_bad_archive_and_wrong_owner_rejected(self):
        post = store.normalize(parse(page("[{" + PHOTO + "}]")), [])
        item = {
            **post.assets[0],
            "post_id": KEY,
            "handle": "alice",
            "status": "ready",
            "sha256": "a" * 64,
            "bytes": 128,
        }
        for change in ({"handle": "bob"}, {"status": "failed"}, {"post_id": OLDER}, {"bytes": 0}):
            with self.assertRaisesRegex(ValueError, "x_archive_mismatch"):
                store.receipts({"bucket": ARCHIVE_BUCKET, "objects": [{**item, **change}]}, post)
        mock = MagicMock()
        mock.get_object.return_value = {"Body": StreamingBody(io.BytesIO(b"y"), 1)}
        with (
            patch.object(store.object_store, "client", return_value=mock),
            self.assertRaisesRegex(ValueError, "x_archive_corrupt"),
        ):
            store._copy(
                {**item, "bytes": 1, "sha256": hashlib.sha256(b"x").hexdigest()},
                "image",
                io.BytesIO(),
            )

    def test_known_id_skips_details_and_archive(self):
        cursor = MagicMock()
        source = {"handle": "alice"}
        cursor.fetchone.side_effect = [source, {"external_content_id": KEY, "incomplete": False}]
        with (
            patch.object(worker, "database") as db,
            patch.object(worker, "profile", return_value=Profile("Alice", "1", "Nickname", KEY)),
            patch.object(worker, "sync_profile") as sync,
            patch.object(worker, "detail") as detail,
            patch.object(worker, "archive_report") as archive,
        ):
            db.return_value.__enter__.return_value = cursor
            result = worker.collect_source(uuid4(), Path("/unused"))
            self.assertEqual(result["inserted"], 0)
            sync.assert_called_once()
            detail.assert_not_called()
            archive.assert_not_called()

    def test_retry_incomplete_latest_only_and_preserve_erasure(self):
        cursor = MagicMock()
        prior = {
            "external_content_id": KEY,
            "status": "active",
            "body_erased_at": None,
            "visible": True,
            "incomplete": True,
        }
        cursor.fetchone.return_value = prior
        self.assertTrue(store.needs_intake(cursor, uuid4(), KEY))
        self.assertFalse(store.needs_intake(cursor, uuid4(), OLDER))
        for change in ({"status": "deleted"}, {"body_erased_at": "2026-01-01"}, {"visible": False}):
            cursor.fetchone.return_value = {**prior, **change}
            self.assertFalse(store.needs_intake(cursor, uuid4(), KEY))

    def test_profile_failures_keep_specific_reason_and_retry_decision(self):
        with patch.object(worker, "database") as db, patch.object(worker, "detail") as detail:
            db.return_value.__enter__.return_value.fetchone.return_value = {"handle": "alice"}
            for error, retry in [
                ("x_profile_not_found", False),
                ("x_http_429", True),
                ("x_fetch_failed", True),
            ]:
                with patch.object(worker, "profile", side_effect=PageError(error, retry)):
                    result = worker.collect_source(uuid4(), Path("/unused"))
                    self.assertEqual(result["errors"][0]["reason"], error)
                    self.assertEqual(result["errors"][0]["retryable"], retry)
            detail.assert_not_called()

    def test_detail_failure_cannot_backfill_older_or_start_archive(self):
        with (
            patch.object(worker, "database") as db,
            patch.object(worker, "profile", return_value=Profile("Alice", "1", "Nickname", KEY)),
            patch.object(worker, "sync_profile"),
            patch.object(worker, "detail", side_effect=PageError("x_post_mismatch")) as detail,
            patch.object(worker, "archive_report") as archive,
        ):
            db.return_value.__enter__.return_value.fetchone.side_effect = [
                {"handle": "alice"},
                None,
            ]
            error = worker.collect_source(uuid4(), Path("/unused"))["errors"][0]
            self.assertEqual((error["stage"], error["external_id"]), ("detail", KEY))
            detail.assert_called_once()
            archive.assert_not_called()

    def test_storage_denial_prevents_even_staging_download(self):
        source = {"handle": "alice"}
        row = parse(page("[{" + PHOTO + "}]"))
        with (
            patch.object(worker, "database") as db,
            patch.object(worker, "profile", return_value=Profile("Alice", "1", "Nickname", KEY)),
            patch.object(worker, "sync_profile"),
            patch.object(worker, "detail", return_value=row),
            patch.object(worker, "archive_report") as archive,
        ):
            db.return_value.__enter__.return_value.fetchone.side_effect = [
                source,
                None,
                {"blocked": 1},
            ]
            result = worker.collect_source(uuid4(), Path("/unused"))
            self.assertEqual(result["errors"][0]["reason"], "x_storage_not_allowed")
            archive.assert_not_called()
