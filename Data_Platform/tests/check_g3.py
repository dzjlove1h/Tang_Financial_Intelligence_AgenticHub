"""G3. Reuse old transcripts and merge just the selected, silent visual interval."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app import manual_video as video
from app.ai_media import VideoRef, get_asset
from app.db import database
from app.evidence_store import load_manifest
from app.manual_call import send
from tests.manual_samples import archive, prepare, response
from tests.video_samples import render


def cue(text, start=100, end=900, kind="caption"):
    return dict(start_ms=start, end_ms=end, kind=kind, text=text, quality="candidate")


class VisualTest(TestCase):
    def setUp(self):
        prepare(self, image=False)
        with TemporaryDirectory() as tmp:
            raw = render(Path(tmp) / "sample.mp4", audio="sine=frequency=330").read_bytes()
        self.ref = VideoRef(**archive(self.case, raw, "video"), start_ms=1000, end_ms=2500)
        with database() as db:
            self.manifest = load_manifest(db, self.case.actor, self.case.content, 1, video=True)
            self.asset = get_asset(db, self.manifest, self.ref)

    def transcript(self, raw, segments=(), state="succeeded", version=1):
        with database() as db:
            db.execute(
                """INSERT INTO data.content_transcripts(object_id,model_name,
                input_content_version,processing_status,transcript) VALUES (%s,'paraformer-test',%s,%s,%s)
                RETURNING id""",
                (str(self.ref.object_id), version, state, raw),
            )
            tid = db.fetchone()["id"]
            for segment in segments:
                db.execute(
                    """INSERT INTO data.content_transcript_segments(transcript_id,kind,
                    start_ms,end_ms,text) VALUES (%s,%s,%s,%s,%s)""",
                    (tid, *segment),
                )

    def prior(self):
        with database() as db:
            return video.existing(db, self.manifest).get(self.ref.sha256)

    def test_visual_merge_speech_and_conflict(self):
        self.transcript(
            "收入120万元", [("speech", 1000, 2000, "收入120万元"), ("frame", 2000, 2000, "标题")]
        )
        prior = self.prior()
        self.send.assert_not_called()
        self.send.return_value = response(
            json.dumps(
                {
                    "events": [
                        cue("收入120万元"),
                        cue("收入125万元", 200, 1000, "screen_text"),
                        cue("红色曲线[不清]", 300, 1100, "scene"),
                    ]
                }
            )
        )
        items = video.inspect_clip(self.asset, self.ref, send)
        self.assertEqual(items[0]["start_ms"], 1100)
        self.assertEqual(items[2]["quality"], "uncertain")
        self.assertEqual(self.send.call_count, 1)
        args = self.send.call_args.args
        self.assertEqual(args[2]["model"], "glm-5.3-flash")
        self.assertNotIn("120万", str(args[2]["messages"]))
        result = video.merge(prior, [(self.ref, items)])
        stats = result["result_meta"]["coverage"]
        self.assertEqual(stats["groups"], 4)
        self.assertEqual(stats["conflicts"], 2)
        self.assertEqual(stats["speech_segments"], 1)
        self.assertEqual(stats["last_speech_ms"], 2000)
        self.assertEqual(stats["last_visual_ms"], 2100)
        self.assertEqual(stats["state"], "partial")
        self.assertFalse(stats["duration_known"])
        self.assertEqual(len(result["rows"][0]["structured"]["sources"]), 2)
        self.assertEqual(prior, self.prior())
        with database() as db:
            db.execute(
                "SELECT 1 FROM data.media_analyses WHERE source_id=%s", (self.manifest.source_id,)
            )
            self.assertIsNone(db.fetchone())

    def test_no_audio_inference_or_invalid_times(self):
        with patch("app.manual_video.silent_clip", return_value=b"fake"):
            for bad in [
                cue("伪造口播", kind="speech"),
                cue("超限", end=1501),
                cue("反向", 700, 600),
                cue("负数", -1, 1000),
            ]:
                self.send.return_value = response(json.dumps({"events": [bad]}))
                with self.assertRaises(ValueError):
                    video.inspect_clip(self.asset, self.ref, send)
            self.send.return_value = response('{"events":[]}')
            self.assertIsNone(
                video.merge(None, [(self.ref, video.inspect_clip(self.asset, self.ref, send))])
            )

    def test_timed_subtitles_and_untimed(self):
        self.transcript("[00:01–00:02] 第三季度", state="failed")
        prior = self.prior()
        self.assertEqual(prior.events[0]["kind"], "subtitle")
        self.assertEqual(prior.events[0]["start_ms"], 1000)
        self.assertTrue(prior.partial)
        with database() as db:
            db.execute(
                "UPDATE data.content_transcripts SET transcript='无时间码' WHERE object_id=%s",
                (str(self.ref.object_id),),
            )
        prior = self.prior()
        self.assertEqual(prior.events[0]["precision"], "unknown")
        self.assertIsNone(video.merge(prior, [])["result_meta"]["coverage"]["last_evidence_ms"])
        self.send.assert_not_called()

    def test_wrong_version_or_revoked_skipped(self):
        self.transcript("不属于该文章版本", version=2)
        self.assertIsNone(self.prior())
        with database() as db:
            db.execute(
                "UPDATE data.content_transcripts SET input_content_version=1,processing_status='revoked' WHERE object_id=%s",
                (str(self.ref.object_id),),
            )
        self.assertIsNone(self.prior())
        self.send.assert_not_called()
