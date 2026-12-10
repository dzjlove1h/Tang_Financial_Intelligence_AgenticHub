"""Check TTS retry behavior without starting the local model."""

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from uuid import uuid4

from app import qwen_tts


class QwenRetryTest(unittest.TestCase):
    def test_queue_and_brief_disconnect_do_not_consume_synthesis_budget(self):
        clock = 0.0
        task_id = uuid4().hex
        origin = "http://localhost:8008"
        leases = []

        def sleep(seconds):
            nonlocal clock
            clock += seconds

        def provider_state(base, task):
            self.assertEqual((base, task), (origin, task_id))
            if clock < 620:
                return {"status": "queued"}
            if clock < 660:
                raise URLError("temporary disconnection")
            if clock < 1040:
                return {"status": "processing"}
            return {"status": "completed"}

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(qwen_tts.time, "monotonic", side_effect=lambda: clock),
            patch.object(qwen_tts.time, "sleep", side_effect=sleep),
            patch.object(qwen_tts, "provider_task", side_effect=provider_state),
            patch.object(qwen_tts, "urlopen", return_value=io.BytesIO(b"audio")) as download,
        ):
            path = Path(directory) / "part.wav"
            qwen_tts.fetch_chunk(origin, task_id, path, lambda: leases.append(clock))
            self.assertEqual(path.read_bytes(), b"audio")
            download.assert_called_once_with(f"{origin}/tts/tasks/{task_id}/audio", timeout=45)
        self.assertIn(630, leases)
        self.assertGreater(len(leases), 20)

    def test_resume_prefers_completed_matching_audio_and_ignores_missing_tasks(self):
        origin = "http://localhost:8008"
        stale = str(uuid4())
        queued = str(uuid4())
        completed = str(uuid4())
        details = {"text": "用于验收的正文。", "speaker": "Serena", "language": "Chinese"}
        with patch.object(
            qwen_tts,
            "provider_task",
            side_effect=[
                HTTPError(origin, 404, "removed", None, None),
                {**details, "status": "processing"},
                {**details, "status": "completed"},
            ],
        ):
            matches = qwen_tts.reusable_tasks(
                origin, [(origin, stale), (origin, queued), (origin, completed)], "zh-CN", "Serena"
            )
        self.assertEqual(matches, {details["text"]: completed})


if __name__ == "__main__":
    unittest.main()
