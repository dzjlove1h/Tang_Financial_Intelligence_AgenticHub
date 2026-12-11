import sys
import sqlite3
import tempfile
import threading
import time
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import service


class FakeModel:
    @classmethod
    def from_pretrained(cls, *args, **kwargs):
        return cls()

    def warmup(self, **kwargs):
        pass

    def generate_custom_voice_streaming(self, **kwargs):
        yield np.zeros(2400, dtype=np.float32), 24000, {"total_steps_so_far": 8}


class FakeInference:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class ServiceTest(unittest.TestCase):
    def test_existing_database_is_migrated_without_losing_tasks(self):
        with tempfile.TemporaryDirectory() as directory:
            original = service.DATA, service.DB, service.OUTPUT
            root = Path(directory)
            service.DATA, service.DB, service.OUTPUT = root / "data", root / "data/db.sqlite3", root / "output"
            service.DATA.mkdir()
            try:
                with closing(sqlite3.connect(service.DB)) as conn, conn:
                    conn.execute("""CREATE TABLE tasks (id TEXT PRIMARY KEY, text TEXT NOT NULL,
                        language TEXT NOT NULL, speaker TEXT NOT NULL, status TEXT NOT NULL,
                        error TEXT, file_path TEXT, duration_seconds REAL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        stream_enabled INTEGER NOT NULL DEFAULT 0,
                        stream_mode TEXT NOT NULL DEFAULT 'sentence')""")
                    conn.execute("INSERT INTO tasks(id,text,language,speaker,status,stream_enabled) VALUES (?,?,?,?,?,?)",
                                 ("b" * 32, "排队", "Chinese", "Serena", "queued", 1))
                    conn.execute("INSERT INTO tasks(id,text,language,speaker,status) VALUES (?,?,?,?,?)",
                                 ("c" * 32, "运行中", "Chinese", "Serena", "processing"))
                service.initialize()
                queued = service.get_task("b" * 32)
                failed = service.get_task("c" * 32)
                self.assertEqual((queued["status"], queued["stream_mode"], queued["priority"], queued["cancel_requested"]),
                                 ("queued", "model", 0, 0))
                self.assertEqual(failed["status"], "failed")
            finally:
                service.DATA, service.DB, service.OUTPUT = original

    def test_interrupt_at_publish_and_completion_boundaries(self):
        with tempfile.TemporaryDirectory() as directory:
            original = service.DATA, service.DB, service.OUTPUT
            root = Path(directory)
            service.DATA, service.DB, service.OUTPUT = root / "data", root / "data/db.sqlite3", root / "output"
            try:
                service.initialize()
                task_id = "a" * 32
                with service.connect() as conn:
                    conn.execute("INSERT INTO tasks(id,text,language,speaker,status,cancel_requested) VALUES (?,?,?,?,?,1)",
                                 (task_id, "测试", "Chinese", "Serena", "processing"))
                temp = service.OUTPUT / f"{task_id}.tmp.wav"
                target = service.OUTPUT / f"{task_id}.wav"
                temp.write_bytes(b"test")
                with self.assertRaises(service.TaskInterrupted):
                    service.finish_task(task_id, temp, target, 1.0)
                self.assertFalse(target.exists())
                with self.assertRaises(service.TaskInterrupted):
                    service.save_chunk(task_id, 0, 24000, np.ones(10, dtype=np.int16))
                self.assertFalse((service.chunk_dir(task_id) / "00000000.pcm").exists())
                with service.connect() as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM task_chunks WHERE task_id=?", (task_id,)).fetchone()[0], 0)
                service.initialize()
                self.assertEqual(service.get_task(task_id)["status"], "cancelled")
            finally:
                service.DATA, service.DB, service.OUTPUT = original

    def test_task_generation_download_and_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service.DATA = root / "data"
            service.DB = service.DATA / "tasks.sqlite3"
            service.OUTPUT = root / "output"
            service.MODEL = root
            fake_torch = types.SimpleNamespace(
                cuda=types.SimpleNamespace(is_available=lambda: True, empty_cache=lambda: None),
                bfloat16="bfloat16", inference_mode=FakeInference,
            )
            previous = {name: sys.modules.get(name) for name in ("torch", "faster_qwen3_tts")}
            sys.modules["torch"] = fake_torch
            sys.modules["faster_qwen3_tts"] = types.SimpleNamespace(FasterQwen3TTS=FakeModel)
            try:
                with TestClient(service.app) as client:
                    response = client.post("/tts/tasks", json={"text": "第一句。" * 40, "speaker": "serena"})
                    self.assertEqual(response.status_code, 202)
                    task_id = response.json()["task_id"]
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        task = client.get(f"/tts/tasks/{task_id}").json()
                        if task["status"] in ("completed", "failed"):
                            break
                        time.sleep(0.05)
                    self.assertEqual(task["status"], "completed", task)
                    self.assertGreater(task["duration_seconds"], 0)
                    self.assertTrue(Path(task["file_path"]).is_file())
                    audio = client.get(task["audio_url"])
                    self.assertEqual(audio.status_code, 200)
                    self.assertEqual(audio.content[:4], b"RIFF")
                    resources = client.get("/tts/tasks", params={"status": "completed", "limit": 1}).json()
                    self.assertEqual(resources["total"], 1)
                    self.assertEqual(resources["items"][0]["task_id"], task_id)
                    self.assertEqual(resources["items"][0]["speaker"], "Serena")
                    wav = Path(task["file_path"])
                    deletion = client.delete(f"/tts/tasks/{task_id}")
                    self.assertEqual(deletion.status_code, 200)
                    self.assertEqual(deletion.json(), {"task_id": task_id, "status": "deleted"})
                    self.assertFalse(wav.exists())
                    self.assertEqual(client.get(f"/tts/tasks/{task_id}").status_code, 404)
                    self.assertEqual(client.get(task["audio_url"]).status_code, 404)
                    self.assertEqual(client.delete(f"/tts/tasks/{task_id}").status_code, 404)

                    started = threading.Event()
                    release = threading.Event()

                    def slow_generate(*args, **kwargs):
                        started.set()
                        if not release.wait(10):
                            raise RuntimeError("test timed out")
                        yield np.zeros(2400, dtype=np.float32), 24000, {"total_steps_so_far": 8}

                    with patch.object(FakeModel, "generate_custom_voice_streaming", slow_generate):
                        try:
                            running = client.post("/tts/tasks", json={"text": "正在生成"}).json()["task_id"]
                            self.assertTrue(started.wait(5))
                            queued = client.post("/tts/tasks", json={"text": "等待生成"}).json()["task_id"]
                            self.assertEqual(client.get(f"/tts/tasks/{queued}").json()["status"], "queued")
                            self.assertEqual(client.delete(f"/tts/tasks/{running}").status_code, 409)
                            self.assertEqual(client.delete(f"/tts/tasks/{queued}").status_code, 200)
                            self.assertEqual(client.get(f"/tts/tasks/{queued}").status_code, 404)
                        finally:
                            release.set()
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            current = client.get(f"/tts/tasks/{running}").json()
                            if current["status"] in ("completed", "failed"):
                                break
                            time.sleep(0.05)
                        self.assertEqual(current["status"], "completed", current)
                        self.assertEqual(client.delete(f"/tts/tasks/{running}").status_code, 200)
                    self.assertEqual(client.post("/tts/tasks", json={"text": "  "}).status_code, 422)
                    self.assertEqual(client.post("/tts/tasks", json={"text": "hi", "speaker": "unknown"}).status_code, 422)
                    self.assertEqual(client.get("/tts/tasks/missing").status_code, 404)
            finally:
                for name, value in previous.items():
                    if value is None:
                        sys.modules.pop(name, None)
                    else:
                        sys.modules[name] = value


if __name__ == "__main__":
    unittest.main()
