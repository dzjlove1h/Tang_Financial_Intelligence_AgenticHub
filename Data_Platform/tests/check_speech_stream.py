"""Incremental checks for relay resume, legacy jobs and mid-stream access changes."""

import io
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app import speech_stream


class SpeechStreamTest(unittest.TestCase):
    def test_provider_disconnect_resumes_after_last_delivered_chunk(self):
        base = "http://host.docker.internal:8008"
        task = uuid4()
        receipt = {"provider_url": base, "task_id": task}
        job = {"status": "running", "body": "短文", "receipts": [receipt]}
        audio = dict(sample_rate=24000, channels=1, encoding="pcm_s16le", audio_base64="AAE=")

        class FirstConnection(io.BytesIO):
            def readline(self, size):
                result = super().readline(size)
                if not result:
                    raise TimeoutError()
                return result

        replies = [
            io.BytesIO(json.dumps({"text": "短文", "stream_url": "/provider-only"}).encode()),
            FirstConnection(speech_stream.line("audio", sequence=0, **audio)),
            io.BytesIO(
                speech_stream.line("audio", sequence=1, **audio) + speech_stream.line("completed")
            ),
        ]
        with (
            patch.dict("os.environ", {"DP_TTS_BASE_URL": base}),
            patch.object(speech_stream, "urlopen", side_effect=replies) as open_stream,
            patch.object(speech_stream, "sleep"),
        ):
            out = [json.loads(event) for event in speech_stream.events(lambda: job, job)]

        self.assertEqual([chunk["sequence"] for chunk in out if chunk["type"] == "audio"], [0, 1])
        self.assertEqual(out[-1], {"type": "completed", "next_sequence": 2})
        self.assertTrue(open_stream.call_args_list[-1].args[0].endswith("/stream?from_chunk=1"))

    def test_legacy_provider_task_waits_for_the_existing_archive(self):
        base = "http://host.docker.internal:8008"
        job = {
            "status": "running",
            "body": "短文",
            "receipts": [{"provider_url": base, "task_id": uuid4()}],
        }
        response = io.BytesIO(json.dumps({"text": "短文", "stream_url": None}).encode())
        with (
            patch.dict("os.environ", {"DP_TTS_BASE_URL": base}),
            patch.object(speech_stream, "urlopen", return_value=response) as get,
        ):
            out = [json.loads(event)["type"] for event in speech_stream.events(lambda: job, job)]
        self.assertEqual(out, ["start", "fallback"])
        get.assert_called_once()

    def test_browser_resume_omits_chunks_it_already_received(self):
        base = "http://host.docker.internal:8008"
        job = {
            "status": "running",
            "body": "短文",
            "receipts": [{"provider_url": base, "task_id": uuid4()}],
        }
        audio = dict(sample_rate=24000, channels=1, encoding="pcm_s16le", audio_base64="AAE=")
        replies = [
            io.BytesIO(json.dumps({"text": "短文", "stream_url": "/stream"}).encode()),
            io.BytesIO(
                speech_stream.line("audio", sequence=0, **audio)
                + speech_stream.line("audio", sequence=1, **audio)
                + speech_stream.line("completed")
            ),
        ]
        with (
            patch.dict("os.environ", {"DP_TTS_BASE_URL": base}),
            patch.object(speech_stream, "urlopen", side_effect=replies),
        ):
            out = [
                json.loads(event) for event in speech_stream.events(lambda: job, job, from_chunk=1)
            ]
        self.assertEqual([event["sequence"] for event in out if event["type"] == "audio"], [1])
        self.assertEqual(out[-1], {"type": "completed", "next_sequence": 2})

    def test_access_change_terminates_stream(self):
        job = {"status": "queued", "body": "短文", "receipts": []}

        with patch.object(speech_stream, "sleep"):
            out = [
                json.loads(event)
                for event in speech_stream.events(lambda: {"status": "revoked"}, job)
            ]
        self.assertEqual(out[-1], {"type": "error", "code": "speech_unavailable"})

    def test_provider_cancellation_terminates_instead_of_falling_back(self):
        base = "http://host.docker.internal:8008"
        job = {
            "status": "running",
            "body": "短文",
            "receipts": [{"provider_url": base, "task_id": uuid4()}],
        }
        replies = [
            io.BytesIO(json.dumps({"text": "短文", "stream_url": "/stream"}).encode()),
            io.BytesIO(speech_stream.line("error", status="cancelled")),
        ]
        with (
            patch.dict("os.environ", {"DP_TTS_BASE_URL": base}),
            patch.object(speech_stream, "urlopen", side_effect=replies),
        ):
            out = [json.loads(event) for event in speech_stream.events(lambda: job, job)]
        self.assertEqual(out[-1], {"type": "error", "code": "speech_interrupted"})
