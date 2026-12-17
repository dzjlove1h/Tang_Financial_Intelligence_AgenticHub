import asyncio
import base64
import json
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path

import numpy as np
import requests
import soundfile as sf
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import service


class FakeInference:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeModel:
    second_started = threading.Event()
    release = threading.Event()
    fail_second = False
    calls = 0
    inputs = []

    @classmethod
    def from_pretrained(cls, *args, **kwargs):
        return cls()

    def warmup(self, **kwargs):
        pass

    def generate_custom_voice_streaming(self, **kwargs):
        type(self).calls += 1
        type(self).inputs.append(kwargs["text"])
        yield np.full(2400, 0.2, dtype=np.float32), 24000, {"total_steps_so_far": 8}
        self.second_started.set()
        if not self.release.wait(10):
            raise RuntimeError("test timed out")
        if self.fail_second:
            raise RuntimeError("inference failed")
        yield np.full(2400, 0.2, dtype=np.float32), 24000, {"total_steps_so_far": 16}


class StreamingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original_paths = (service.DATA, service.DB, service.OUTPUT, service.MODEL)
        root = Path(self.tmp.name)
        service.DATA, service.DB, service.OUTPUT, service.MODEL = root / "data", root / "data/db.sqlite3", root / "output", root
        service.state.update(status="loading", error=None)
        FakeModel.calls = 0
        FakeModel.inputs = []
        FakeModel.fail_second = False
        FakeModel.second_started.clear()
        FakeModel.release.clear()
        self.previous = {name: sys.modules.get(name) for name in ("torch", "faster_qwen3_tts")}
        sys.modules["torch"] = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None),
                                                     bfloat16="bfloat16", inference_mode=FakeInference)
        sys.modules["faster_qwen3_tts"] = types.SimpleNamespace(FasterQwen3TTS=FakeModel)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(128)
        self.base = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(service.app, log_level="error"))
        self.thread = threading.Thread(target=lambda: asyncio.run(self.server.serve(sockets=[self.sock])))
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.server.started)

    def tearDown(self):
        FakeModel.release.set()
        self.server.should_exit = True
        self.thread.join(10)
        self.sock.close()
        for name, value in self.previous.items():
            if value is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = value
        service.DATA, service.DB, service.OUTPUT, service.MODEL = self.original_paths
        self.tmp.cleanup()

    def test_live_never_stores_text_chunks_or_audio(self):
        with requests.post(self.base + "/tts/live", json={"text": "仅在本页朗读。"}, timeout=10, stream=True) as reply:
            self.assertEqual(reply.status_code, 200)
            self.assertIn("no-store", reply.headers["Cache-Control"])
            lines = reply.iter_lines()
            self.assertEqual(json.loads(next(lines)), {"type": "start", "stream_mode": "live"})
            first = json.loads(next(lines))
            self.assertEqual(first["type"], "audio")
            self.assertNotIn("task_id", first)
            self.assertTrue(FakeModel.second_started.wait(3))
            with service.connect() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
            FakeModel.release.set()
            self.assertEqual([json.loads(line)["type"] for line in lines], ["audio", "completed"])
        with service.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM task_chunks").fetchone()[0], 0)
        self.assertFalse([p for p in service.OUTPUT.rglob("*") if p.is_file()])

    def test_live_rejects_interruption_and_handles_failure_in_memory(self):
        for payload in [{"text": "无干扰", "interrupt_current": True}, {"text": "文" * 6001}]:
            self.assertEqual(requests.post(self.base + "/tts/live", json=payload, timeout=5).status_code, 422)
        FakeModel.fail_second = True
        FakeModel.release.set()
        response = requests.post(self.base + "/tts/live", json={"text": "语音失败"}, timeout=10)
        self.assertEqual(json.loads(response.content.splitlines()[-1]), {"type": "error", "code": "speech_failed"})
        with service.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tasks").fetchone()[0], 0)
        self.assertFalse([p for p in service.OUTPUT.rglob("*") if p.is_file()])

    def test_incremental_replay_and_delete(self):
        response = requests.post(self.base + "/tts/stream", json={"text": "第一句。第二句。"}, timeout=5)
        self.assertEqual(response.status_code, 202)
        task = response.json()
        self.assertEqual(task["stream_mode"], "model")
        with requests.get(self.base + task["stream_url"], stream=True, timeout=10) as stream:
            lines = stream.iter_lines()
            first = json.loads(next(lines))
            audio = json.loads(next(lines))
            self.assertEqual(first["type"], "start")
            self.assertEqual(first["stream_mode"], "model")
            self.assertEqual(audio["type"], "audio")
            self.assertEqual(audio["sequence"], 0)
            self.assertEqual(audio["encoding"], "pcm_s16le")
            self.assertTrue(FakeModel.second_started.wait(5))
            self.assertEqual(FakeModel.calls, 1)
            self.assertEqual(requests.get(self.base + "/tts/tasks/" + task["task_id"], timeout=5).json()["status"], "processing")
            self.assertEqual(requests.delete(self.base + "/tts/tasks/" + task["task_id"], timeout=5).status_code, 409)
        # Disconnecting does not cancel generation; the second chunk is replayable.
        FakeModel.release.set()
        replay = requests.get(self.base + task["stream_url"], params={"from_chunk": 1}, timeout=10)
        events = [json.loads(line) for line in replay.iter_lines()]
        self.assertEqual([e["type"] for e in events], ["start", "audio", "completed"])
        self.assertEqual(events[1]["sequence"], 1)
        pcm = base64.b64decode(audio["audio_base64"]) + base64.b64decode(events[1]["audio_base64"])
        status = requests.get(self.base + "/tts/tasks/" + task["task_id"], timeout=5).json()
        wav, sr = sf.read(status["file_path"], dtype="int16")
        self.assertEqual(sr, 24000)
        self.assertEqual(wav.astype("<i2").tobytes(), pcm)
        self.assertEqual(requests.get(self.base + task["stream_url"], params={"from_chunk": 3}, timeout=5).status_code, 416)
        self.assertEqual(requests.delete(self.base + "/tts/tasks/" + task["task_id"], timeout=5).status_code, 200)
        self.assertFalse(service.chunk_dir(task["task_id"]).exists())
        self.assertEqual(requests.get(self.base + task["stream_url"], timeout=5).status_code, 404)

    def test_failure_is_terminal_event(self):
        FakeModel.fail_second = True
        task = requests.post(self.base + "/tts/stream", json={"text": "第一句。第二句。"}, timeout=5).json()
        with requests.get(self.base + task["stream_url"], stream=True, timeout=10) as stream:
            lines = stream.iter_lines()
            self.assertEqual(json.loads(next(lines))["type"], "start")
            self.assertEqual(json.loads(next(lines))["type"], "audio")
            FakeModel.release.set()
            error = json.loads(next(lines))
            self.assertEqual(error["type"], "error")
            self.assertIn("inference failed", error["error"])

    def test_interrupt_stream_prioritizes_new_task_and_preserves_queued_task(self):
        first = requests.post(self.base + "/tts/stream", json={"text": "原任务。"}, timeout=5).json()
        self.assertTrue(FakeModel.second_started.wait(5))
        queued = requests.post(self.base + "/tts/tasks", json={"text": "先前排队。", "interrupt_current": False}, timeout=5).json()
        original = requests.get(self.base + "/tts/tasks/" + first["task_id"], timeout=5).json()
        self.assertFalse(original["cancel_requested"])
        self.assertEqual(requests.get(self.base + "/tts/tasks/" + queued["task_id"], timeout=5).json()["status"], "queued")

        replacement = requests.post(self.base + "/tts/stream", json={"text": "切换音色。", "speaker": "Vivian", "interrupt_current": True}, timeout=5).json()
        self.assertEqual(replacement["interrupted_task_id"], first["task_id"])
        self.assertTrue(requests.get(self.base + "/tts/tasks/" + first["task_id"], timeout=5).json()["cancel_requested"])
        FakeModel.release.set()
        events = [json.loads(line) for line in requests.get(self.base + first["stream_url"], timeout=10).iter_lines()]
        self.assertEqual([event["type"] for event in events], ["start", "audio", "error"])
        self.assertEqual(events[-1]["status"], "cancelled")
        self.assertEqual(requests.get(self.base + "/tts/tasks/" + first["task_id"], timeout=5).json()["status"], "cancelled")
        self.assertEqual(requests.get(self.base + "/tts/tasks/" + first["task_id"] + "/audio", timeout=5).status_code, 409)

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            replacement_status = requests.get(self.base + "/tts/tasks/" + replacement["task_id"], timeout=5).json()
            queued_status = requests.get(self.base + "/tts/tasks/" + queued["task_id"], timeout=5).json()
            if replacement_status["status"] in ("completed", "failed") and queued_status["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        self.assertEqual(replacement_status["status"], "completed", replacement_status)
        self.assertEqual(queued_status["status"], "completed", queued_status)
        self.assertEqual(FakeModel.inputs, ["原任务。", "切换音色。", "先前排队。"])

    def test_interrupt_ordinary_task(self):
        first = requests.post(self.base + "/tts/tasks", json={"text": "普通任务。"}, timeout=5).json()
        self.assertTrue(FakeModel.second_started.wait(5))
        replacement = requests.post(self.base + "/tts/stream", json={"text": "新的任务。", "interrupt_current": True}, timeout=5).json()
        self.assertEqual(replacement["interrupted_task_id"], first["task_id"])
        FakeModel.release.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = requests.get(self.base + "/tts/tasks/" + first["task_id"], timeout=5).json()
            replacement_status = requests.get(self.base + "/tts/tasks/" + replacement["task_id"], timeout=5).json()
            if status["status"] == "cancelled" and replacement_status["status"] in ("completed", "failed"):
                break
            time.sleep(0.05)
        self.assertEqual(status["status"], "cancelled", status)
        self.assertEqual(replacement_status["status"], "completed", replacement_status)
        self.assertIsNone(status["audio_url"])


if __name__ == "__main__":
    unittest.main()
