"""Verify DeepSeek request forwarding and upstream error translation."""

import io
import json
import unittest
from email.message import Message
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi import HTTPException

from app.deepseek import ChatRequest, chat_completion, list_models, router


class DeepSeekTests(unittest.TestCase):
    def test_endpoints_require_member(self):
        from app.auth import current_actor

        for route in router.routes:
            self.assertIn(
                current_actor, [item.call for item in route.dependant.dependencies], route.path
            )

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only-provider-key"})
    def test_models_match_upstream_access_and_filter_unknown_ids(self):
        with patch(
            "app.ai_providers._client.open",
            return_value=io.BytesIO(b'{"data":[{"id":"unknown"},{"id":"deepseek-v4-pro"}]}'),
        ):
            models = list_models()
        self.assertEqual([item.id for item in models.items], ["deepseek-v4-pro"])
        self.assertIsNone(models.default_model)

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only-provider-key"})
    def test_chat_sends_selected_model_and_returns_typed_completion(self):
        upstream = {
            "id": "reply",
            "object": "chat.completion",
            "created": 1,
            "model": "deepseek-v4-pro",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "OK"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
        }
        request = ChatRequest(
            model="deepseek-v4-pro", messages=[{"role": "user", "content": "Test"}], thinking=True
        )
        with patch(
            "app.ai_providers._client.open", return_value=io.BytesIO(json.dumps(upstream).encode())
        ) as forward:
            response = chat_completion(request)
        forwarded = forward.call_args.args[0]
        payload = json.loads(forwarded.data)
        self.assertEqual(payload["model"], "deepseek-v4-pro")
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(
            forwarded.unredirected_hdrs["Authorization"], "Bearer test-only-provider-key"
        )
        self.assertEqual(response.choices[0].message.content, "OK")
        self.assertEqual(response.usage.total_tokens, 4)

    @patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-only-provider-key"})
    def test_rate_limit_retains_safe_retry_header(self):
        headers = Message()
        headers["Retry-After"] = "8"
        error = HTTPError("https://api.deepseek.com/models", 429, "provider error", headers, None)
        with (
            patch("app.ai_providers._client.open", side_effect=error),
            self.assertRaises(HTTPException) as failed,
        ):
            list_models()
        self.assertEqual(failed.exception.status_code, 429)
        self.assertEqual(failed.exception.headers, {"Retry-After": "8"})


if __name__ == "__main__":
    unittest.main()
