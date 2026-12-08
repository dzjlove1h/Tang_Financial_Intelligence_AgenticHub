"""Check local binary archival, validation and replay without external network requests."""

import hashlib
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError
from botocore.response import StreamingBody

from app.x_archive import archive_file, read_media
from scripts.archive_x_media import attachments


class Download(BytesIO):
    status = 200

    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}


class ArchiveTests(unittest.TestCase):
    def test_incomplete_and_wrong_response_bodies(self):
        for response in (Download(b"html"), Download(b"\xff\xd8\xffdata", 30)):
            with self.assertRaises(ValueError):
                read_media(response, BytesIO(), "image")

    def test_unverified_author_is_excluded(self):
        row = {"handle": "alice", "post_id": "42", "status": "author_mismatch", "assets": []}
        self.assertEqual(attachments(row), [])

    def test_local_file_is_kept_when_rustfs_is_unavailable(self):
        job = {
            "kind": "video",
            "role": "video",
            "handle": "Alice",
            "post_id": "42",
            "url": "https://video.twimg.com/ext_tw_video/42/clip.mp4",
        }
        payload = b"\x00\x00\x00\x18ftypisom" + b"local-only-test"
        with tempfile.TemporaryDirectory() as folder, patch("app.x_archive.build_opener") as opener:
            opener.return_value.open.return_value = Download(payload)
            row = archive_file(Path(folder), job, store_error="object store offline")
            self.assertEqual(row["status"], "local_only")
            self.assertEqual((Path(folder) / row["file"]).read_bytes(), payload)
            self.assertNotIn("object_key", row)

    def test_two_copies_replay_and_local_recovery(self):
        payload = b"\xff\xd8\xff" + b"media bytes"
        digest = hashlib.sha256(payload).hexdigest()
        job = {
            "kind": "image",
            "role": "image",
            "url": "https://pbs.twimg.com/media/a.jpg",
            "handle": "Alice",
            "post_id": "42",
        }
        missing = ClientError(
            {"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
            "HeadObject",
        )
        info = {"Metadata": {"sha256": digest}, "ContentLength": len(payload)}
        store = MagicMock()
        store.head_object.side_effect = [missing, info, info]
        store.get_object.side_effect = lambda **kwargs: {
            "Body": StreamingBody(BytesIO(payload), len(payload))
        }
        store.download_fileobj.side_effect = lambda bucket, key, file: file.write(payload)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("app.x_archive.object_store.client", return_value=store),
            patch("app.x_archive.build_opener") as opener,
        ):
            opener.return_value.open.return_value = Download(payload)
            folder = Path(tmp)
            first = archive_file(folder, job)
            path = folder / first["file"]
            self.assertEqual(path.read_bytes(), payload)
            self.assertEqual(first["sha256"], digest)
            self.assertEqual(first, archive_file(folder, job))
            path.unlink()
            self.assertEqual(first, archive_file(folder, job))
            self.assertEqual(path.read_bytes(), payload)
            opener.return_value.open.assert_called_once()
            store.upload_file.assert_called_once()


if __name__ == "__main__":
    unittest.main()
