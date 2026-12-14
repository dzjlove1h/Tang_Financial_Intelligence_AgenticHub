"""Test the native ASGI transport without opening a network socket."""

import json
import unittest
from unittest.mock import AsyncMock, patch

from app import local_api


class LocalApiTests(unittest.IsolatedAsyncioTestCase):
    async def respond(self, media_type, data):
        messages = []
        headers = [(b"content-type", media_type), (b"content-length", str(len(data)).encode())]

        async def backend(scope, receive, send):
            await send(dict(type="http.response.start", status=200, headers=headers))
            await send(dict(type="http.response.body", body=data, more_body=True))
            await send(dict(type="http.response.body", body=b"", more_body=False))

        async def capture(message):
            messages.append(message)

        with patch.object(local_api, "api", backend):
            await local_api.app({"type": "http"}, AsyncMock(), capture)
        self.assertEqual(messages[0]["headers"], headers)
        self.assertEqual(messages[0]["status"], 200)
        self.assertEqual(b"".join(m["body"] for m in messages[1:]), data)
        self.assertTrue(all(m["more_body"] for m in messages[1:-1]))
        self.assertFalse(messages[-1]["more_body"])
        return messages[1:-1]

    async def test_multibyte_json_and_final_empty_frame(self):
        data = json.dumps({"title": "完整图文" * 6000}, ensure_ascii=False).encode()
        parts = await self.respond(b"application/json; charset=utf-8", data)
        self.assertGreater(len(parts), 1)
        self.assertLessEqual(max(len(m["body"]) for m in parts), local_api.CHUNK_SIZE)

    async def test_binary_image_keeps_bytes_and_order(self):
        data = bytes(range(256)) * 513
        parts = await self.respond(b"image/jpeg", data)
        self.assertEqual(len(parts), 5)

    async def test_small_json_events_and_video_are_not_split(self):
        for media_type, n in (
            (b"application/json", 18),
            (b"text/event-stream", 70000),
            (b"video/mp4", 90000),
        ):
            self.assertEqual(len(await self.respond(media_type, b"x" * n)), 1)

    async def test_lifespan_delegates_unchanged(self):
        scope = {"type": "lifespan"}
        receive, send = AsyncMock(), AsyncMock()
        with patch.object(local_api, "api", new_callable=AsyncMock) as api:
            await local_api.app(scope, receive, send)
            api.assert_awaited_once_with(scope, receive, send)
