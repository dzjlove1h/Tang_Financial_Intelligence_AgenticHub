"""G1 manual input and wire contract under real database roles, isolated object storage."""

import base64
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from app import ai_media as media
from app.ai_gateway import list_models
from app.main import app
from app.video_probe import probe
from tests.check_deepseek_summary import sample_image
from tests.manual_samples import allow, archive, prepare, response
from tests.video_samples import render


class MediaTest(TestCase):
    def setUp(self):
        prepare(self)
        self.params = dict(
            content_id=self.case.content,
            version=1,
            model="deepseek-flash",
            input=self.ref,
            question="图中写了什么？",
            confirm_paid=True,
        )

    def call(self, **changes):
        return media.media_completion(
            media.MediaRequest(**(self.params | changes)), self.case.actor
        )

    def test_model_capability_and_inline_bytes(self):
        self.assertIn("/v1/ai/media/completions", app.openapi()["paths"])
        self.assertEqual(
            [m.input_modalities for m in list_models().items],
            [("text", "image"), ("text",), ("text", "video")],
        )
        self.assertEqual(self.call().usage.prompt_tokens, 102)
        self.send.assert_called_once()
        body = self.send.call_args.args[2]
        url = body["messages"][0]["content"][0]["image_url"]["url"]
        self.assertEqual(base64.b64decode(url.split(",")[1]), sample_image())
        self.assertFalse(body["stream"])
        self.assertNotIn("fixture", str(body))

    def test_untrusted_inputs_no_calls(self):
        for change in (
            dict(url="https://example.com"),
            dict(input=self.ref | {"data": "bad"}),
            dict(confirm_paid=1),
            dict(version=True),
            dict(input=self.ref | {"type": "video", "start_ms": 0, "end_ms": 18001}),
        ):
            with self.assertRaises(ValidationError):
                self.call(**change)
        for change in (
            dict(confirm_paid=False),
            dict(model="glm-5.3-flash"),
            dict(model="deepseek-v4-pro"),
            dict(input=self.ref | {"object_id": str(uuid4())}),
            dict(input=self.ref | {"sha256": "f" * 64}),
        ):
            with self.assertRaises(HTTPException):
                self.call(**change)
        for key in ("DP_MM_MEDIA_API", "DP_MM_ALLOW_PAID", "DP_MM_ALLOWLIST", "DP_MM_MODE"):
            with patch.dict(os.environ, {key: "off"}), self.assertRaises(HTTPException):
                self.call()
        allow(self.case, "image", False)
        with self.assertRaises(HTTPException) as exc:
            self.call()
        self.assertEqual(exc.exception.detail, "media_export_denied")
        self.send.assert_not_called()

    def test_invalid_result_or_revoked_at_return(self):
        self.send.return_value = response(reason="length")
        with self.assertRaises(HTTPException) as exc:
            self.call()
        self.assertEqual(exc.exception.status_code, 502)

        def revoke(*_):
            allow(self.case, "summary", False)
            return response()

        self.send.side_effect = revoke
        with self.assertRaises(HTTPException) as exc:
            self.call()
        self.assertEqual(exc.exception.status_code, 403)
        self.assertEqual(self.send.call_count, 2)

    def test_silent_slice_and_boundaries(self):
        with TemporaryDirectory() as tmp:
            raw = render(Path(tmp) / "in.mp4", audio="sine=frequency=440", subs=True).read_bytes()
            ref = archive(self.case, raw, "video") | {"start_ms": 1000, "end_ms": 2750}
            for changes in ({"end_ms": 3400}, {"sha256": "0" * 64}):
                with self.assertRaises(HTTPException):
                    self.call(input=ref | changes, model="glm-5.3-flash")
            with (
                patch.dict(os.environ, {"DP_MM_NATIVE_VIDEO": "false"}),
                self.assertRaises(HTTPException),
            ):
                self.call(input=ref, model="glm-5.3-flash")
            self.send.assert_not_called()
            self.call(input=ref, model="glm-5.3-flash")
            body = self.send.call_args.args[2]
            self.assertNotIn("thinking", body)
            url = body["messages"][0]["content"][0]["video_url"]["url"]
            path = Path(tmp) / "out.mp4"
            path.write_bytes(base64.b64decode(url.split(",")[1]))
            info = probe(path, "video/mp4")
            self.assertEqual([t["kind"] for t in info["tracks"]], ["video"])
            self.assertEqual(info["duration_ms"], 1750)
