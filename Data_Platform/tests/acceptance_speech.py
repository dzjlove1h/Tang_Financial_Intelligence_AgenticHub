"""026: offline audio transport fixture. No input retention beyond the temporary task."""

import io
import os
import wave
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, HTTPException, Response

app = FastAPI()
tasks = {}


@app.post("/tts/tasks")
def create(body: dict) -> dict:
    """Accept a local fixture or reject malformed text with 422."""
    if not body.get("text"):
        raise HTTPException(422)
    tid = uuid4().hex
    tasks[tid] = body
    return {"task_id": tid}


@app.get("/tts/tasks/{tid}")
def read(tid: str) -> dict:
    """A removed fixture is unavailable (404)."""
    if tid not in tasks:
        raise HTTPException(404)
    return dict(tasks[tid], status="completed")


@app.get("/tts/tasks/{tid}/audio")
def audio(tid: str) -> Response:
    """Return a deterministic WAV while the fixture exists. Unknown tasks return 404."""
    read(tid)
    stream = io.BytesIO()
    with wave.open(stream, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(24000)
        # Keep playback live past the UI clock's first full second and the pause/seek assertion.
        f.writeframes(bytes(24000 * 2 * 6))
    return Response(stream.getvalue(), media_type="audio/wav")


@app.delete("/tts/tasks/{tid}")
def remove(tid: str) -> dict:
    """Forget the test message. Removal is idempotent."""
    tasks.pop(tid, None)
    return {"ok": True}


if __name__ == "__main__":
    if os.getenv("DP_FUSION_TEST_ISOLATED") != "1" or os.getenv("PGHOST") != "db":
        raise RuntimeError("Use the internal acceptance stack")
    uvicorn.run(app, host="0.0.0.0", port=8008, access_log=False)
