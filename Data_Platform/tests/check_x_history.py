"""Offline regression checks for the public X index collector."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.collect_x_history import IndexPage, collect
from scripts.collect_x_history import main as collect_history
from scripts.collect_x_media import scan_media
from scripts.x_post_media import BASE, PostMediaPage


class PublicHistoryTests(unittest.TestCase):
    def test_history_runs_detail_check_for_the_selected_handle(self):
        with tempfile.TemporaryDirectory() as output:
            folder = Path(output)
            account = {
                "handle": "openAI",
                "posts": {},
                "indexes": {s: {"result": "no_next_link"} for s in ("xoutlier", "offmedian")},
            }
            (folder / "openai.json").write_text(json.dumps(account))
            argv = ["collect_x_history.py", "--handle", "openAI", "--output", output, "--resume"]
            with (
                patch("sys.argv", argv),
                patch(
                    "scripts.collect_x_history.followed_x_handles", return_value=["openai", "alice"]
                ),
                patch("scripts.collect_x_history.scan_media") as scan,
                patch("scripts.collect_x_history.archive_results") as archive,
            ):
                collect_history()
                scan.assert_called_once_with(folder, ["openai"], complete_list=False)
                archive.assert_called_once_with(folder, scan.return_value, "archive-selected.json")

    def test_default_checks_posts_with_index_text_and_reuses_verified_detail(self):
        class Details:
            def __init__(self):
                self.count = 0
                self.fail = False

            def fetch(self, url):
                self.count += 1
                if self.fail:
                    raise TimeoutError("detail timed out")
                return (
                    f'<link rel="canonical" href="{url}"><div class="tweet-card">'
                    '<a href="/alice">Alice</a><div class="tweet-text">'
                    '<div class="dynamic-link-content">Body<br>continued</div>'
                    '<div class="quoted-tweet"><div class="dynamic-link-content">quote</div></div>'
                    '<div class="media-carousel"><img src="https://pbs.twimg.com/media/A.jpg">'
                    '<video src="https://video.twimg.com/media/B.mp4"></video></div>'
                    "</div></div>"
                )

        with tempfile.TemporaryDirectory() as output:
            folder = Path(output)
            obs = {"post_url": "https://x.com/alice/status/42", "public_text": "Index excerpt"}
            post = {"post_id": "42", "observations": {"index": obs}}
            (folder / "alice.json").write_text(json.dumps({"posts": {"42": post}}))
            details = Details()
            with patch("scripts.collect_x_media.PublicIndex", return_value=details):
                (row,) = scan_media(folder, ["alice"])
                self.assertEqual(row["content_parts"], ["image", "text", "video"])
                self.assertEqual(row["detail_text"], "Body\ncontinued")
                self.assertEqual(scan_media(folder, ["alice"]), [row])
                self.assertEqual(details.count, 1)
                details.fail = True
                (failed,) = scan_media(folder, ["alice"], refresh=True)
                self.assertEqual(failed["content_parts"], ["media_unknown", "text"])
                self.assertEqual(failed["last_verified"]["status"], "media_found")
                self.assertEqual(json.loads((folder / "media-all.json").read_text()), [failed])

    def test_only_primary_attachments_are_attributed(self):
        page = PostMediaPage()
        page.feed(
            f'<link rel="canonical" href="{BASE}42">'
            '<div class="tweet-card"><a href="/alice">Alice</a>'
            '<img src="https://pbs.twimg.com/profile_images/1.jpg">'
            '<div class="quoted-tweet"><div class="media-carousel">'
            '<img src="https://pbs.twimg.com/media/quoted.jpg"></div></div>'
            '<div class="media-carousel"><img src="https://pbs.twimg.com/media/photo.jpg">'
            '<video poster="https://pbs.twimg.com/ext_tw_video_thumb/1/frame.jpg">'
            '<source src="https://video-s.twimg.com/ext_tw_video/1/file.mp4"></video>'
            '</div></div><div class="tweet-card"><div class="media-carousel">'
            '<img src="https://pbs.twimg.com/media/unrelated.jpg"></div></div>'
        )
        result = page.result("42", "Alice")
        self.assertEqual(result["status"], "media_found")
        self.assertEqual([a["kind"] for a in result["assets"]], ["image", "video"])
        self.assertEqual(result["assets"][0]["url"], "https://pbs.twimg.com/media/photo.jpg")
        self.assertEqual(
            result["assets"][1]["variants"], ["https://video-s.twimg.com/ext_tw_video/1/file.mp4"]
        )
        self.assertEqual(page.result("43", "Alice")["status"], "unverified_page")
        self.assertEqual(page.result("42", "Bob")["assets"], [])

    def test_quote_and_unrelated_authors_are_excluded(self):
        page = IndexPage("offmedian", "Alice")
        page.feed(
            '<article><time datetime="2025-02-01"></time>'
            '<p class="text-[15.5px]">My <span>post</span></p>'
            '<p class="leading-relaxed">Quoted person</p>'
            '<a data-slot="button" href="https://x.com/alice/status/42">View on X</a></article>'
            '<article><p class="text-[15.5px]">Someone else</p>'
            '<a data-slot="button" href="https://x.com/bob/status/99">View on X</a></article>'
        )
        self.assertEqual(list(page.posts), ["42"])
        self.assertEqual(page.posts["42"]["public_text"], "My post")
        self.assertEqual(page.posts["42"]["published_at"], "2025-02-01")

    def test_resume_after_page_limit_and_repeat(self):
        class Pages:
            base = "https://example.test/u/"

            def fetch(self, url):
                card = '<tr><a class="post-link" href="https://x.com/Alice/status/42">abc</a></tr>'
                if "page=2" in url:
                    return card.replace("42", "43")
                return card + '<a rel="next" href="?page=2">Next</a>'

        with tempfile.TemporaryDirectory() as output:
            path = Path(output) / "alice.json"
            state = {"indexes": {}, "posts": {}}
            collect("Alice", "xoutlier", Pages(), path, state, 1)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["indexes"]["xoutlier"]["result"], "page_limit")
            collect("Alice", "xoutlier", Pages(), path, saved, 1)
            collect("Alice", "xoutlier", Pages(), path, saved, 2)
            self.assertEqual(set(saved["posts"]), {"42", "43"})
            self.assertEqual(saved["indexes"]["xoutlier"]["result"], "no_next_link")


if __name__ == "__main__":
    unittest.main()
