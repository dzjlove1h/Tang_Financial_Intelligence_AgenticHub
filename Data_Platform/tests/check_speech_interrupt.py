"""Check switch dispatch, upstream payload and the worker's terminal state."""

import io
import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from app import qwen_tts, speech, speech_worker
from app.auth import Actor


class SpeechInterruptTest(unittest.TestCase):
    def test_dispatch_records_a_single_priority_task_for_the_worker(self):
        cursor = Mock()
        previous, new_job, content = [uuid4() for _ in range(3)]
        cursor.fetchone.return_value = {"task_id": str(previous)}
        actor = Actor(str(uuid4()), str(uuid4()), "member")
        request = speech.SpeechRequest(interrupt_job_id=previous)
        base = "http://model:8008"
        provider_id = uuid4().hex
        with (
            patch.object(qwen_tts, "provider_base", return_value=base),
            patch.object(qwen_tts, "provider_task", return_value={"status": "processing"}),
            patch.object(
                qwen_tts,
                "urlopen",
                return_value=io.BytesIO(json.dumps({"task_id": provider_id}).encode()),
            ) as submit,
        ):
            speech.interrupt_for_switch(
                cursor, content, 1, request, "Vivian", actor, str(new_job), "甲" * 600
            )

        http_request = submit.call_args.args[0]
        self.assertEqual(http_request.full_url, base + "/tts/stream")
        self.assertEqual(
            json.loads(http_request.data),
            {
                "text": "甲" * 400,
                "language": "Chinese",
                "speaker": "Vivian",
                "interrupt_current": True,
            },
        )
        self.assertEqual(
            cursor.execute.call_args_list[0].args[1][1:3], (actor.org_id, actor.user_id)
        )
        self.assertEqual(cursor.execute.call_args.args[1][:3], (base, provider_id, str(new_job)))

    def test_a_queued_previous_provider_task_does_not_interrupt_other_work(self):
        cursor = Mock()
        previous = uuid4()
        cursor.fetchone.return_value = {"task_id": str(previous)}
        actor = Actor(str(uuid4()), str(uuid4()), "member")
        with (
            patch.object(qwen_tts, "provider_task", return_value={"status": "queued"}),
            patch.object(qwen_tts, "submit_chunk") as submit,
        ):
            speech.interrupt_for_switch(
                cursor,
                uuid4(),
                1,
                speech.SpeechRequest(interrupt_job_id=previous),
                "Vivian",
                actor,
                str(uuid4()),
                "切换音色",
            )
        submit.assert_not_called()

    def test_cancelled_task_finishes_without_retry_or_archive(self):
        with patch.object(qwen_tts, "provider_task", return_value={"status": "cancelled"}):
            with self.assertRaises(qwen_tts.SpeechInterrupted) as error:
                qwen_tts.fetch_chunk("http://model:8008", uuid4().hex, Path("unused.wav"), Mock())

        cursor = Mock()
        with patch.object(speech_worker, "database", return_value=nullcontext(cursor)):
            speech_worker.record_failure(
                {"attempts": 1, "id": "old-job", "lease_id": "old-lease"}, error.exception
            )

        update = cursor.execute.call_args.args[1]
        self.assertEqual(update[:2], ("failed", "speech_interrupted"))
        self.assertIs(update[3], False)

    def test_resumed_worker_does_not_resubmit_a_cancelled_task(self):
        base = "http://model:8008"
        cancelled = {"status": "cancelled", "speaker": "Vivian", "language": "Chinese"}
        with patch.object(qwen_tts, "provider_task", return_value=cancelled):
            with self.assertRaises(qwen_tts.SpeechInterrupted):
                qwen_tts.reusable_tasks(base, [(base, uuid4().hex)], "zh-CN", "Vivian")
