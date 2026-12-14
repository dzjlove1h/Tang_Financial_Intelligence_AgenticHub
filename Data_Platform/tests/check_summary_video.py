"""Generate local video fixtures and exercise the real media workers on them."""

import base64
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
from uuid import UUID, uuid4

from check_deepseek_summary import actor, report, sample_image

from app.contents import search
from app.db import database
from app.enrichment import enqueue, process_one, result
from app.ingestion import ManualSubmission, SyncInput, submit, sync
from app.media import (
    MODELS,
    PARAFORMER,
    get_transcript,
    queue,
    recognize_paraformer,
    recognize_pcm,
    work,
)
from app.providers import ManualInput
from app.sources import SourceInput, create_source
from app.storage import Asset, Retention, put_object, set_policy


class VideoTest(TestCase):
    def setUp(self) -> None:
        self.actor = actor()
        self.source = UUID(
            create_source(
                SourceInput(platform="douyin", display_name="自有视频", scope="personal"),
                self.actor,
            )["id"]
        )
        for kind in ("body", "summary", "video", "transcript"):
            set_policy(
                self.source,
                kind,
                Retention(storage_allowed=True, export_allowed=True, basis="自有合成视频验收"),
                self.actor,
            )
        article = ManualInput(
            platform="douyin",
            source_ref=str(self.source),
            title="视频验收",
            body_text="",
            source_url=f"https://example.org/{uuid4()}",
            retention_basis="自有合成视频验收",
        )
        submit(self.source, ManualSubmission(operation_id=uuid4(), document=article), self.actor)
        sync(self.source, SyncInput(operation_id=uuid4()), self.actor)
        self.article = UUID(search(self.actor, limit=3)["items"][0]["id"])

    def video_object(self, path: Path) -> UUID:
        asset = Asset(
            content_id=self.article,
            version=1,
            kind="video",
            media_type="video/mp4",
            data=base64.b64encode(path.read_bytes()).decode("ascii"),
        )
        return UUID(put_object(self.source, asset, self.actor)["id"])

    def test_long_video_resumes_only_failed_segment(self):
        with TemporaryDirectory() as temp:
            speech = Path(__file__).parent / "fixtures" / "summary-speech.flac"
            video = Path(temp) / "interview.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=black:size=96x64:rate=1",
                    "-i",
                    str(speech),
                    "-filter_complex",
                    "[1:a]asplit[a][b];[b]adelay=605000:all=1[d];[a][d]amix=inputs=2:duration=longest:normalize=0[out]",
                    "-map",
                    "0:v",
                    "-map",
                    "[out]",
                    "-shortest",
                    "-c:v",
                    "mpeg4",
                    "-c:a",
                    "aac",
                    str(video),
                ],
                check=True,
            )
            object_id = self.video_object(video)
        job = queue(self.source, object_id, self.actor)
        calls = 0
        use_paraformer = MODELS["video"] == PARAFORMER
        recognizer = recognize_paraformer if use_paraformer else recognize_pcm
        target = "app.media.recognize_paraformer" if use_paraformer else "app.media.recognize_pcm"

        def interrupt_first_segment(data):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("injected segment failure")
            return recognizer(data)

        with patch(target, side_effect=interrupt_first_segment):
            self.assertTrue(work(job["id"]))
        first = get_transcript(self.source, object_id, self.actor)
        self.assertGreater(calls, 10)
        self.assertEqual(first["processing_status"], "failed", first)
        self.assertIn("10:", first["transcript"], first)
        queue(self.source, object_id, self.actor)
        with patch(target, wraps=recognizer) as recognize:
            self.assertTrue(work(job["id"]))
            self.assertEqual(recognize.call_count, 1)
        current = get_transcript(self.source, object_id, self.actor)
        self.assertEqual(current["processing_status"], "succeeded", current)
        self.assertTrue(
            re.search(r"百分之十二点三|12\.3%", current["transcript"].replace(" ", "")), current
        )
        summary = enqueue(self.article, 1, self.actor)
        if os.getenv("SUMMARY_TEST_LIVE") == "1":
            self.assertTrue(process_one(summary["id"]))
            published = result(self.article, 1, self.actor)
            self.assertEqual(published["generation_status"], "succeeded", published)
            self.assertRegex(published["summary"], r"百分之十二点三|12\.3%")
        else:
            with patch(
                "app.enrichment.analyze_deepseek",
                return_value=report("视频中提到营业收入同比增长。"),
            ) as model:
                self.assertTrue(process_one(summary["id"]))
                self.assertIn("视频转写", model.call_args.args[0])
                self.assertIn("10:", model.call_args.args[0])
            self.assertIsNotNone(result(self.article, 1, self.actor)["summary"])

    def test_silent_video_without_text_subtitles_is_not_retried(self):
        with TemporaryDirectory() as temp:
            image, video = Path(temp) / "chart.png", Path(temp) / "chart.mp4"
            image.write_bytes(sample_image())
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-loop",
                    "1",
                    "-i",
                    str(image),
                    "-t",
                    "2",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:v",
                    "mpeg4",
                    str(video),
                ],
                check=True,
            )
            object_id = self.video_object(video)
        job = queue(self.source, object_id, self.actor)
        self.assertTrue(work(job["id"]))
        current = get_transcript(self.source, object_id, self.actor)
        self.assertEqual(current["processing_status"], "failed", current)
        self.assertEqual(current["error_message"], "no_speech_or_subtitles")
        self.assertIsNone(current["transcript"])
        self.assertIsNone(current["retry_at"])
        self.assertFalse(work(job["id"]))

    def test_reference_waits_and_uses_embedded_subtitles_after_archive(self):
        reference = Asset(
            content_id=self.article,
            version=1,
            kind="video",
            media_type="video/mp4",
            source_url="https://example.org/waiting.mp4",
        )
        pending = put_object(self.source, reference, self.actor)
        self.assertEqual(result(self.article, 1, self.actor)["stage"], "waiting_media")
        with TemporaryDirectory() as temp:
            captions, video = Path(temp) / "captions.srt", Path(temp) / "captions.mp4"
            captions.write_text(
                "1\n00:00:00,000 --> 00:00:02,000\n合成财报字幕 收入7842万元。\n", encoding="utf-8"
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=black:size=96x64:rate=1:duration=2",
                    "-i",
                    str(captions),
                    "-map",
                    "0:v",
                    "-map",
                    "1:s",
                    "-c:v",
                    "mpeg4",
                    "-c:s",
                    "mov_text",
                    str(video),
                ],
                check=True,
            )
            with database() as cursor:
                cursor.execute(
                    "DELETE FROM data.content_objects WHERE id=%s AND status='reference'",
                    (pending["id"],),
                )
                self.assertEqual(cursor.rowcount, 1, "Stale reference blocked the archive")
            object_id = self.video_object(video)
        job = queue(self.source, object_id, self.actor)
        self.assertEqual(result(self.article, 1, self.actor)["stage"], "transcribing")
        with (
            patch(
                "app.media.recognize_pcm",
                side_effect=AssertionError("ASR called for captioned video"),
            ),
            patch(
                "app.media.recognize_paraformer",
                side_effect=AssertionError("ASR called for captioned video"),
            ),
        ):
            self.assertTrue(work(job["id"]))
        current = get_transcript(self.source, object_id, self.actor)
        self.assertEqual(current["processing_status"], "succeeded", current)
        self.assertIn("[00:00–00:02] 合成财报字幕 收入7842万元。", current["transcript"])


if __name__ == "__main__":
    main()
