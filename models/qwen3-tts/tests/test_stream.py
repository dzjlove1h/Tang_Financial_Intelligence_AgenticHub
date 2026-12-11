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

    @classmethod
    def from_pretrained(cls, *args, **kwargs):
        return cls()

    def warmup(self, **kwargs):
        pass

    def generate_custom_voice_streaming(self, **kwargs):
        type(self).calls += 1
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


if __name__ == "__main__":
    unittest.main()
