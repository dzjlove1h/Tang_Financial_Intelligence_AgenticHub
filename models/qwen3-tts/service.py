"""Local, single-worker Qwen3-TTS file generation service."""
from __future__ import annotations

import os
import re
import sqlite3
import queue
import threading
import uuid
import asyncio
import base64
import json
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from typing import Literal

import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from model_stream import iter_model_audio

ROOT = Path(__file__).resolve().parent
MODEL = Path(os.environ.get("QWEN_TTS_MODEL", ROOT / "model" / "Qwen3-TTS-12Hz-0.6B-CustomVoice"))
OUTPUT = ROOT / "output"
DATA = ROOT / "data"
DB = DATA / "tasks.sqlite3"
SPEAKERS = ("Vivian", "Serena", "Uncle_Fu", "Dylan", "Eric", "Ryan", "Aiden", "Ono_Anna", "Sohee")
LANGUAGES = ("Auto", "Chinese", "English", "Japanese", "Korean", "German", "French", "Russian", "Portuguese", "Spanish", "Italian")
stop = threading.Event()
state = {"status": "loading", "error": None}
CANCEL_MESSAGE = "任务已被新请求打断"


class TaskInterrupted(Exception):
    """The worker observed a request to stop the current generation."""


@contextmanager
def connect():
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, text TEXT NOT NULL, language TEXT NOT NULL,
            speaker TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
            file_path TEXT, duration_seconds REAL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
        if "stream_enabled" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN stream_enabled INTEGER NOT NULL DEFAULT 0")
        if "stream_mode" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN stream_mode TEXT NOT NULL DEFAULT 'sentence'")
        if "cancel_requested" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
        if "priority" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
        conn.execute("""CREATE TABLE IF NOT EXISTS task_chunks (
            task_id TEXT NOT NULL, sequence INTEGER NOT NULL, sample_rate INTEGER NOT NULL,
            PRIMARY KEY (task_id, sequence))""")
        conn.execute("""UPDATE tasks SET
            status=CASE WHEN cancel_requested=1 THEN 'cancelled' ELSE 'failed' END,
            error=CASE WHEN cancel_requested=1 THEN ? ELSE '服务重启，任务中断，请重新提交' END,
            updated_at=CURRENT_TIMESTAMP WHERE status='processing'""", (CANCEL_MESSAGE,))
        conn.execute("UPDATE tasks SET stream_mode='model' WHERE status='queued' AND stream_enabled=1")


def chunks(text: str, max_chars: int = 100) -> list[str]:
    # Prefer sentence boundaries, then punctuation, while bounding unpunctuated input.
    text = re.sub(r"\s+", " ", text).strip()
    result = []
    while len(text) > max_chars:
        window = text[:max_chars]
        cuts = [m.end() for m in re.finditer(r"[。！？!?；;，,、：: ]", window)]
        cut = cuts[-1] if cuts and cuts[-1] >= max_chars // 3 else max_chars
        result.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        result.append(text)
    return result


def chunk_dir(task_id: str) -> Path:
    return OUTPUT / "streams" / task_id


def save_chunk(task_id: str, sequence: int, sample_rate: int, samples: np.ndarray):
    directory = chunk_dir(task_id)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{sequence:08d}.pcm"
    temp = directory / f"{sequence:08d}.tmp"
    temp.write_bytes(samples.astype("<i2", copy=False).tobytes())
    try:
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            check_interrupted(task_id, conn)
            os.replace(temp, target)
            conn.execute("INSERT INTO task_chunks(task_id, sequence, sample_rate) VALUES (?, ?, ?)",
                         (task_id, sequence, sample_rate))
    finally:
        temp.unlink(missing_ok=True)


def check_interrupted(task_id: str, conn=None):
    if conn is None:
        with connect() as connection:
            return check_interrupted(task_id, connection)
    task = conn.execute("SELECT cancel_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
    if task is None or task["cancel_requested"]:
        raise TaskInterrupted(CANCEL_MESSAGE)


def finish_task(task_id: str, temp: Path, target: Path, duration: float):
    # Serialize the final commit with interrupting submissions.
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        check_interrupted(task_id, conn)
        os.replace(temp, target)
        conn.execute("UPDATE tasks SET status='completed', error=NULL, file_path=?, duration_seconds=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (str(target), duration, task_id))


def get_task(task_id: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    return dict(row) if row else None


def update(task_id: str, status: str, error=None, file_path=None, duration=None):
    with connect() as conn:
        conn.execute("UPDATE tasks SET status=?, error=?, file_path=?, duration_seconds=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (status, error, file_path, duration, task_id))


class LiveSpeech:
    """One non-replayable in-memory stream. No task ID, SQL, PCM directory or WAV file."""

    def __init__(self, text: str, language: str, speaker: str):
        self.text = text
        self.language = language
        self.speaker = speaker
        self.cancelled = threading.Event()
        self.events = queue.Queue(maxsize=12)

    def emit(self, event: dict) -> bool:
        while not stop.is_set() and not self.cancelled.is_set():
            try:
                self.events.put(event, timeout=0.25)
                return True
            except queue.Full:
                pass
        return False

    def synthesize(self, model, torch):
        if self.cancelled.is_set():
            return
        try:
            count = 0
            with torch.inference_mode(), closing(
                iter_model_audio(model, self.text, self.language, self.speaker, chunks)
            ) as stream:
                for waveform, rate in stream:
                    pcm = (np.clip(waveform, -1.0, 1.0 - 1 / 32768) * 32768).astype("<i2")
                    if not self.emit({"type": "audio", "sequence": count, "sample_rate": rate,
                                      "channels": 1, "encoding": "pcm_s16le",
                                      "audio_base64": base64.b64encode(pcm.tobytes()).decode("ascii")}):
                        return
                    count += 1
            self.emit({"type": "completed", "next_sequence": count} if count else
                      {"type": "error", "code": "no_audio"})
        except Exception:
            self.emit({"type": "error", "code": "speech_failed"})
        finally:
            self.text = ""

    async def packets(self):
        try:
            yield '{"type":"start","stream_mode":"live"}\n'
            while not stop.is_set():
                try:
                    event = await asyncio.to_thread(self.events.get, True, 0.25)
                except queue.Empty:
                    continue
                yield json.dumps(event) + "\n"
                if event["type"] != "audio":
                    break
        finally:
            self.cancelled.set()
            self.text = ""


live_queue = queue.Queue(maxsize=4)


def worker():
    try:
        import torch
        from faster_qwen3_tts import FasterQwen3TTS
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA 不可用，请检查显卡驱动和 PyTorch CUDA 环境")
        if not MODEL.is_dir():
            raise RuntimeError(f"找不到本地模型目录: {MODEL}")
        model = FasterQwen3TTS.from_pretrained(str(MODEL), device="cuda:0", dtype=torch.bfloat16,
                                              attn_implementation="sdpa", max_seq_len=2048,
                                              local_files_only=True)
        model.warmup(prefill_len=100)
        state.update(status="ready", error=None)
    except Exception as exc:
        state.update(status="error", error=f"{type(exc).__name__}: {exc}")
        return

    check_live = True
    while not stop.is_set():
        # Share the already loaded CUDA model. Alternate with the durable queue.
        if check_live:
            try:
                live = live_queue.get_nowait()
            except queue.Empty:
                pass
            else:
                try:
                    live.synthesize(model, torch)
                finally:
                    live_queue.task_done()
                    del live
                check_live = False
                continue
        check_live = True
        with connect() as conn:
            # Serialize claiming a queued task with deletion of that same task.
            conn.execute("BEGIN IMMEDIATE")
            task = conn.execute("SELECT * FROM tasks WHERE status='queued' ORDER BY priority DESC, rowid LIMIT 1").fetchone()
            if task:
                conn.execute("UPDATE tasks SET status='processing', updated_at=CURRENT_TIMESTAMP WHERE id=?", (task['id'],))
        if not task:
            stop.wait(0.5)
            continue
        task = dict(task)
        temp = OUTPUT / f"{task['id']}.tmp.wav"
        target = OUTPUT / f"{task['id']}.wav"
        try:
            audio = []
            sample_rate = None
            with torch.inference_mode(), closing(iter_model_audio(model, task["text"], task["language"], task["speaker"], chunks)) as iterator:
                sequence = 0
                while True:
                    check_interrupted(task["id"])
                    try:
                        waveform, sr = next(iterator)
                    except StopIteration:
                        break
                    check_interrupted(task["id"])
                    if sample_rate is not None and sample_rate != sr:
                        raise RuntimeError("生成的音频采样率不一致")
                    sample_rate = sr
                    if task["stream_enabled"]:
                        samples = (np.clip(waveform, -1.0, 1.0 - 1 / 32768) * 32768).astype("<i2")
                        save_chunk(task["id"], sequence, sr, samples)
                        audio.append(samples)
                    else:
                        audio.append(waveform)
                    sequence += 1
            check_interrupted(task["id"])
            merged = np.concatenate(audio)
            sf.write(str(temp), merged, sample_rate, subtype="PCM_16")
            finish_task(task["id"], temp, target, round(len(merged) / sample_rate, 3))
        except TaskInterrupted:
            temp.unlink(missing_ok=True)
            update(task["id"], "cancelled", error=CANCEL_MESSAGE)
        except Exception as exc:
            temp.unlink(missing_ok=True)
            with connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT cancel_requested FROM tasks WHERE id=?", (task["id"],)).fetchone()
                cancelled = row is not None and bool(row["cancel_requested"])
                conn.execute("UPDATE tasks SET status=?, error=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             ("cancelled" if cancelled else "failed", CANCEL_MESSAGE if cancelled else f"{type(exc).__name__}: {exc}", task["id"]))
            if "device-side assert" in str(exc).lower():
                state.update(status="error", error="GPU 计算异常，请重启服务：" + str(exc))
                return
            try:
                torch.cuda.empty_cache()
            except Exception:
                state.update(status="error", error="GPU 状态异常，请重启服务")
                return


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize()
    stop.clear()
    thread = threading.Thread(target=worker, name="tts-worker", daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join(timeout=5)


app = FastAPI(title="本地 Qwen3-TTS", version="1.0.0", lifespan=lifespan)


class TaskRequest(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    language: str = "Chinese"
    speaker: str = "Serena"
    interrupt_current: bool = False

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("文本不能为空")
        return value.strip()

    @field_validator("language")
    @classmethod
    def validate_language(cls, value: str) -> str:
        for language in LANGUAGES:
            if language.casefold() == value.casefold():
                return language
        raise ValueError("不支持的语言")

    @field_validator("speaker")
    @classmethod
    def validate_speaker(cls, value: str) -> str:
        for speaker in SPEAKERS:
            if speaker.casefold() == value.casefold():
                return speaker
        raise ValueError("不支持的音色")


@app.get("/health")
def health():
    return {"status": state["status"], "error": state["error"], "model": str(MODEL)}


@app.get("/preview", include_in_schema=False)
def preview():
    return FileResponse(ROOT / "preview.html", media_type="text/html")


@app.post("/tts/live")
def live_speech(body: TaskRequest):
    """Synthesize once in memory. Disconnecting cancels just this stream."""
    if state["status"] != "ready":
        raise HTTPException(503, "模型尚未就绪")
    if body.interrupt_current or len(body.text) > 6000:
        raise HTTPException(422, "实时朗读只接受单篇文本，不能中断其他任务")
    item = LiveSpeech(body.text, body.language, body.speaker)
    try:
        live_queue.put_nowait(item)
    except queue.Full:
        raise HTTPException(429, "实时朗读繁忙") from None
    return StreamingResponse(item.packets(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})


@app.post("/tts/tasks", status_code=202)
def create_task(body: TaskRequest):
    return insert_task(body, stream_enabled=False)


def insert_task(body: TaskRequest, stream_enabled: bool):
    if state["status"] == "error":
        raise HTTPException(status_code=503, detail=state["error"])
    task_id = uuid.uuid4().hex
    interrupted_task_id = None
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if body.interrupt_current:
            active = conn.execute("SELECT id FROM tasks WHERE status='processing' ORDER BY rowid LIMIT 1").fetchone()
            if active:
                interrupted_task_id = active["id"]
                conn.execute("UPDATE tasks SET cancel_requested=1, updated_at=CURRENT_TIMESTAMP WHERE id=?", (interrupted_task_id,))
        conn.execute("INSERT INTO tasks(id,text,language,speaker,status,stream_enabled,stream_mode,priority) VALUES (?,?,?,?,?,?,?,?)",
                     (task_id, body.text, body.language, body.speaker, "queued", int(stream_enabled), "model", int(body.interrupt_current)))
    result = {"task_id": task_id, "status": "queued"}
    if body.interrupt_current:
        result["interrupted_task_id"] = interrupted_task_id
    if stream_enabled:
        result["stream_url"] = f"/tts/tasks/{task_id}/stream"
        result["stream_mode"] = "model"
    return result


@app.post("/tts/stream", status_code=202)
def create_stream_task(body: TaskRequest):
    return insert_task(body, stream_enabled=True)


def task_response(task: dict):
    task_id = task["id"]
    return {"task_id": task_id, "text": task["text"], "language": task["language"],
            "speaker": task["speaker"], "status": task["status"], "error": task["error"],
            "cancel_requested": bool(task["cancel_requested"]),
            "file_path": task["file_path"], "duration_seconds": task["duration_seconds"],
            "audio_url": f"/tts/tasks/{task_id}/audio" if task["status"] == "completed" else None,
            "stream_url": f"/tts/tasks/{task_id}/stream" if task["stream_enabled"] else None,
            "stream_mode": task["stream_mode"] if task["stream_enabled"] else None,
            "created_at": task["created_at"], "updated_at": task["updated_at"]}


@app.get("/tts/tasks")
def list_tasks(
    status: Literal["queued", "processing", "completed", "failed", "cancelled"] | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    with connect() as conn:
        where = "WHERE status=?" if status else ""
        params = (status,) if status else ()
        total = conn.execute(f"SELECT COUNT(*) FROM tasks {where}", params).fetchone()[0]
        rows = conn.execute(f"SELECT * FROM tasks {where} ORDER BY rowid DESC LIMIT ? OFFSET ?",
                            (*params, limit, offset)).fetchall()
    return {"total": total, "limit": limit, "offset": offset,
            "items": [task_response(dict(row)) for row in rows]}


@app.get("/tts/tasks/{task_id}")
def task_status(task_id: str):
    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task_response(task)


@app.delete("/tts/tasks/{task_id}")
def delete_task(task_id: str):
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        task = conn.execute("SELECT id, status FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task["status"] == "processing":
            raise HTTPException(status_code=409, detail="任务正在生成，请等待完成后删除")
        # Build paths from our own ID, never from an arbitrary database path or request path.
        if not re.fullmatch(r"[0-9a-f]{32}", task_id):
            raise HTTPException(status_code=500, detail="任务 ID 格式无效")
        try:
            directory = chunk_dir(task_id)
            if directory.exists():
                for path in directory.iterdir():
                    if not path.is_file() or not re.fullmatch(r"\d{8}\.(pcm|tmp)", path.name):
                        raise OSError("音频分段目录包含无法识别的文件")
                    path.unlink()
                directory.rmdir()
            (OUTPUT / f"{task_id}.wav").unlink(missing_ok=True)
            (OUTPUT / f"{task_id}.tmp.wav").unlink(missing_ok=True)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"删除音频文件失败：{exc}") from exc
        conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        conn.execute("DELETE FROM task_chunks WHERE task_id=?", (task_id,))
    return {"task_id": task_id, "status": "deleted"}


@app.get("/tts/tasks/{task_id}/audio")
def task_audio(task_id: str):
    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task["status"] != "completed":
        raise HTTPException(status_code=409, detail="音频尚未生成")
    path = OUTPUT / f"{task_id}.wav"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="音频文件不存在")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


def stream_snapshot(task_id: str, sequence: int):
    with connect() as conn:
        task = conn.execute("SELECT status, error FROM tasks WHERE id=?", (task_id,)).fetchone()
        row = conn.execute("SELECT sequence, sample_rate FROM task_chunks WHERE task_id=? AND sequence=?",
                           (task_id, sequence)).fetchone()
    if not task:
        return {"type": "error", "task_id": task_id, "error": "任务已被删除"}
    if row:
        try:
            pcm = (chunk_dir(task_id) / f"{sequence:08d}.pcm").read_bytes()
        except OSError:
            return {"type": "error", "task_id": task_id, "error": "音频分段不存在或无法读取"}
        return {"type": "audio", "task_id": task_id, "sequence": sequence,
                "sample_rate": row["sample_rate"], "channels": 1, "encoding": "pcm_s16le",
                "audio_base64": base64.b64encode(pcm).decode("ascii")}
    if task["status"] == "completed":
        return {"type": "completed", "task_id": task_id, "next_sequence": sequence,
                "audio_url": f"/tts/tasks/{task_id}/audio"}
    if task["status"] in ("failed", "cancelled"):
        return {"type": "error", "task_id": task_id, "status": task["status"], "error": task["error"]}
    if task["status"] == "queued" and state["status"] == "error":
        return {"type": "error", "task_id": task_id, "error": "服务不可用，任务仍在队列中：" + str(state["error"])}
    return None


@app.get("/tts/tasks/{task_id}/stream")
def task_stream(task_id: str, from_chunk: int = Query(default=0, ge=0)):
    task = get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not task["stream_enabled"]:
        raise HTTPException(status_code=409, detail="该任务不是流式任务，请下载完整音频")
    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM task_chunks WHERE task_id=?", (task_id,)).fetchone()[0]
    if from_chunk > count:
        raise HTTPException(status_code=416, detail=f"from_chunk 超出当前可用范围，当前分段数为 {count}")

    async def events():
        sequence = from_chunk
        yield json.dumps({"type": "start", "task_id": task_id, "from_chunk": sequence,
                          "stream_mode": task["stream_mode"]}, ensure_ascii=False) + "\n"
        while True:
            event = await asyncio.to_thread(stream_snapshot, task_id, sequence)
            if event is None:
                await asyncio.sleep(0.25)
                continue
            yield json.dumps(event, ensure_ascii=False) + "\n"
            if event["type"] != "audio":
                break
            sequence += 1

    return StreamingResponse(events(), media_type="application/x-ndjson", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
