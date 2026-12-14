"""Incremental /v1/ai checks. Use an isolated local acceptance database and stubbed upstream."""

import io
import json
import os
import secrets
import socket
import threading
import time
from email.message import Message
from http.client import HTTPConnection
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import uuid4

import uvicorn
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app import ai_gateway, enrichment
from app.auth import current_actor
from app.cutover import bootstrap
from app.identity import provision
from app.main import app
from app.storage import Retention, set_policy
from tests import check_deepseek_summary as fixture

CHAT = "/v1/ai/chat/completions"
OLD = "/v1/deepseek/chat/completions"
MESSAGES = [{"role": "user", "content": "Synthetic request"}]
LAB = {
    "id": "lab",
    "base_url": "https://provider.invalid/v1/",
    "enabled": True,
    "models": [
        {"id": "small", "model": "test/small-2026", "name": "Small", "max_tokens": 128},
        {"id": "large", "model": "test/large-2026", "name": "Large"},
    ],
}
CONFIG = {
    "DP_AI_PROVIDERS_JSON": json.dumps([LAB]),
    "DP_AI_LAB_API_KEY": "stub-lab",
    "DP_AI_DEFAULT_MODEL": "deepseek-flash",
    "DEEPSEEK_API_KEY": "stub-deepseek",
    "DP_GLM_ENABLED": "false",
    "DP_MEMBER_SUMMARIES_PER_HOUR": "30",
    "DP_GLM_MODEL": "channel-variant",
    "DP_GLM_BASE_URL": "https://glm.invalid/test",
    "GLM_API_KEY": "stub-glm",
}


def upstream(*args, **kwargs):
    reply = {
        "id": "synthetic",
        "object": "chat.completion",
        "created": 1,
        "model": "internal-model-id",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "test answer",
                    "reasoning_content": "private",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
        "private": "private",
    }
    return io.BytesIO(json.dumps(reply).encode())


class RegistryTest(TestCase):
    @patch.dict(os.environ, CONFIG, clear=True)
    def test_local_catalog_contains_only_configured_models_no_secrets_or_calls(self):
        with patch("app.ai_providers._client.open") as send:
            models = ai_gateway.list_models()
            self.assertEqual(
                [m.id for m in models.items],
                ["deepseek-flash", "deepseek-v4-pro", "small", "large"],
            )
            self.assertEqual(models.default_model, "deepseek-flash")
            for internal in ("stub-", ".invalid", "channel-variant", "test/small"):
                self.assertNotIn(internal, models.model_dump_json())
            with patch.dict(os.environ, {"DP_AI_LAB_API_KEY": "", "DEEPSEEK_API_KEY": ""}):
                self.assertEqual(
                    ai_gateway.list_models().model_dump(), {"items": [], "default_model": None}
                )
            send.assert_not_called()

    @patch.dict(os.environ, CONFIG, clear=True)
    def test_reject_invalid_config_without_leaking_values(self):
        for invalid in [
            [LAB, LAB],
            [{**LAB, "id": "deepseek"}],
            [{**LAB, "base_url": "https://secret@provider.invalid/v1"}],
            [{**LAB, "base_url": "http://provider.invalid"}],
            [{**LAB, "base_url": "https://provider.invalid/?key=secret"}],
            [{**LAB, "models": [{**LAB["models"][0], "id": "deepseek-flash"}]}],
            [{**LAB, "models": LAB["models"] * 2}],
            [{**LAB, "key_env": "APP_DB_PASSWORD"}],
        ]:
            with (
                patch.dict(os.environ, {"DP_AI_PROVIDERS_JSON": json.dumps(invalid)}),
                self.assertRaises(HTTPException) as failure,
            ):
                ai_gateway.list_models()
            self.assertEqual(failure.exception.status_code, 503)
            self.assertNotIn("secret", str(failure.exception))

    @patch.dict(os.environ, CONFIG, clear=True)
    def test_disabled_routes_and_missing_defaults_never_switch_provider(self):
        with (
            patch.dict(
                os.environ,
                {
                    "DP_AI_PROVIDERS_JSON": json.dumps([{**LAB, "enabled": False}]),
                    "DP_AI_DEFAULT_MODEL": "small",
                },
            ),
            patch("app.ai_providers._client.open") as send,
        ):
            self.assertIsNone(ai_gateway.list_models().default_model)
            with self.assertRaises(HTTPException) as failed:
                ai_gateway.chat_completion(ai_gateway.TextRequest(messages=MESSAGES), None)
            self.assertEqual(failed.exception.status_code, 503)
            send.assert_not_called()

    @patch.dict(os.environ, CONFIG, clear=True)
    def test_article_worker_stays_pinned_despite_chat_default(self):
        report = fixture.report(fixture.BODY).analysis.model_dump_json()
        reply = {"choices": [{"finish_reason": "stop", "message": {"content": report}}]}
        with (
            patch.dict(os.environ, {"DP_AI_DEFAULT_MODEL": "small"}),
            patch(
                "app.ai_providers._client.open", return_value=io.BytesIO(json.dumps(reply).encode())
            ) as send,
        ):
            self.assertEqual(
                enrichment.analyze_deepseek(fixture.BODY).analysis.summary, fixture.BODY
            )
            self.assertEqual(
                send.call_args.args[0].full_url, "https://api.deepseek.com/chat/completions"
            )
            self.assertEqual(json.loads(send.call_args.args[0].data)["model"], "deepseek-flash")


class ArticleChatTest(TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("DP_ENV") != "local" or not os.environ.get("DP_AI_TEST_ISOLATED") == "1":
            raise RuntimeError("Use the isolated ai-gateway acceptance case")
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
        cls.thread = threading.Thread(
            target=cls.server.run, kwargs={"sockets": [sock]}, daemon=True
        )
        cls.thread.start()
        cls.addClassCleanup(cls.stop)
        for _ in range(100):
            if cls.server.started:
                return
            time.sleep(0.05)
        raise RuntimeError("Loopback server unavailable")

    @classmethod
    def stop(cls):
        cls.server.should_exit = True
        cls.thread.join(5)

    def setUp(self):
        self.enterContext(patch.dict(os.environ, CONFIG))
        self.send = self.enterContext(patch("app.ai_providers._client.open", side_effect=upstream))
        code = "ai-" + uuid4().hex
        token = provision(code, "Synthetic", "admin")
        self.actor = current_actor(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
        secret = secrets.token_urlsafe()
        bootstrap(self.actor.org_id, self.actor.user_id, code, "owner", "Synthetic", secret)
        self.fixture = fixture.SummaryTest()
        with patch.object(fixture, "actor", return_value=self.actor):
            self.fixture.setUp()
        self.enterContext(patch.dict(os.environ, {"PGUSER": "dp_app"}))
        self.headers = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{self.port}",
        }
        login = self.call(
            "/v1/auth/login", 200, {"org_code": code, "login": "owner", "password": secret}
        )
        self.headers.update(
            {
                "Cookie": self.cookie,
                "X-CSRF-Token": login["csrf_token"],
                "X-Article-ID": str(self.fixture.content),
                "X-Article-Version": "1",
            }
        )

    def call(self, path, status, body=None, drop=()):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            headers = {k: v for k, v in self.headers.items() if k not in drop}
            conn.request(
                "GET" if body is None else "POST",
                path,
                None if body is None else json.dumps(body),
                headers,
            )
            res = conn.getresponse()
            self.assertEqual(res.status, status, path)
            self.assertIn("no-store", res.getheader("Cache-Control", ""))
            self.assertIsNotNone(res.getheader("X-Request-ID"))
            if res.getheader("Set-Cookie"):
                self.cookie = res.getheader("Set-Cookie").split(";")[0]
            self.retry_after = res.getheader("Retry-After")
            return json.loads(res.read())
        finally:
            conn.close()

    def test_http_auth_csrf_scope_and_invalid_requests_have_no_io(self):
        self.call("/v1/ai/models", 401, drop=("Cookie",))
        self.call(CHAT, 401, {"messages": MESSAGES}, drop=("Cookie",))
        self.call(CHAT, 403, {"messages": MESSAGES}, drop=("X-CSRF-Token",))
        self.call(CHAT, 403, {"messages": MESSAGES}, drop=("X-Article-ID",))
        self.call(CHAT, 403, {"messages": MESSAGES}, drop=("X-Article-Version",))
        with patch.dict(self.headers, {"X-Article-Version": "2"}):
            self.call(CHAT, 403, {"messages": MESSAGES})
        for extra in [
            {"model": "unknown"},
            {"model": None},
            {"model": "glm-5.3-flash"},
            {"model": "small", "thinking": True},
            {"model": "small", "max_tokens": 129},
            {"base_url": "https://other.invalid"},
            {"api_key": "private"},
            {"provider": "lab"},
            {"stream": True},
            {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
        ]:
            self.call(CHAT, 422, {"messages": MESSAGES, **extra})
        self.call(OLD, 422, {"messages": MESSAGES, "model": "small"})
        self.send.assert_not_called()

    def test_manual_catalog_routes_each_model_once(self):
        template = Path(__file__).resolve().parents[1] / "ai-providers.env.example"
        lines = template.read_text(encoding="utf-8").splitlines()
        (config,) = (line for line in lines if line.startswith("DP_AI_PROVIDERS_JSON="))
        providers = json.loads(config.split("=", 1)[1].strip("'"))
        for provider in providers:
            self.assertIs(provider["enabled"], False)
            provider["enabled"] = True
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_AI_PROVIDERS_JSON": json.dumps(providers),
                    "DP_GLM_ENABLED": "true",
                    "DP_GLM_BASE_URL": "https://open.bigmodel.cn/api/paas/v4",
                    "DP_GLM_MODEL": "glm-5.3-flash",
                    "DP_AI_MOONSHOT_API_KEY": "stub-moonshot",
                    "DP_AI_MINIMAX_API_KEY": "stub-minimax",
                },
            )
        )
        routes = {
            "deepseek": ("https://api.deepseek.com", ["deepseek-flash", "deepseek-v4-pro"]),
            "glm": (
                "https://open.bigmodel.cn/api/paas/v4",
                [
                    "glm-5.3-flash",
                    "glm-5.3-flashx",
                    "glm-5.3-flashx-legal",
                    "glm-5.4",
                ],
            ),
            "moonshot": (
                "https://api.moonshot.cn/v1",
                [
                    "kimi-k3.1-pro",
                    "kimi-k3.1-pro-highspeed",
                    "kimi-k3",
                ],
            ),
            "minimax": (
                "https://api.minimax.cn/v1",
                [
                    "MiniMax-M4",
                    "MiniMax-M3.1-Flash",
                    "MiniMax-M3",
                ],
            ),
        }
        info = self.call("/v1/ai/models", 200)
        self.assertEqual(info["default_model"], "deepseek-flash")
        self.assertCountEqual(
            [(item["provider"], item["id"]) for item in info["items"]],
            [
                (supplier, model.lower())
                for supplier, (_, models) in routes.items()
                for model in models
            ],
        )
        self.send.assert_not_called()
        for supplier, (base, models) in routes.items():
            for model in models:
                alias = model.lower()
                with self.subTest(model=alias):
                    self.send.reset_mock()
                    data = self.call(CHAT, 200, {"model": alias, "messages": MESSAGES})
                    self.send.assert_called_once()
                    self.assertEqual((data["provider"], data["model"]), (supplier, alias))
                    request = self.send.call_args.args[0]
                    self.assertEqual(request.full_url, base + "/chat/completions")
                    self.assertEqual(
                        request.unredirected_hdrs["Authorization"], f"Bearer stub-{supplier}"
                    )
                    self.assertEqual(json.loads(request.data)["model"], model)
        self.assertEqual(self.fixture.read()["processing_status"], "unprocessed")

    def test_configured_models_use_alias_own_key_and_normalized_output(self):
        info = self.call("/v1/ai/models", 200)
        self.assertEqual(info["default_model"], "deepseek-flash")
        self.send.assert_not_called()
        for model in LAB["models"]:
            data = self.call(CHAT, 200, {"model": model["id"], "messages": MESSAGES})
            self.assertEqual(data["provider"], "lab")
            self.assertEqual(data["model"], model["id"])
            self.assertEqual(data["usage"]["total_tokens"], 4)
            self.assertNotIn("private", json.dumps(data))
            request = self.send.call_args.args[0]
            self.assertEqual(request.full_url, "https://provider.invalid/v1/chat/completions")
            self.assertEqual(request.unredirected_hdrs["Authorization"], "Bearer stub-lab")
            self.assertEqual(
                json.loads(request.data),
                {
                    "model": model["model"],
                    "max_tokens": model.get("max_tokens", 1024),
                    "stream": False,
                    "messages": MESSAGES,
                },
            )
        self.assertEqual(self.fixture.read()["processing_status"], "unprocessed")

    def test_extend_deepseek_without_changing_the_legacy_model_set(self):
        extra = {**LAB, "id": "deepseek", "base_url": "https://api.deepseek.com"}
        with patch.dict(os.environ, {"DP_AI_PROVIDERS_JSON": json.dumps([extra])}):
            self.call(OLD, 422, {"model": "small", "messages": MESSAGES})
            result = self.call(
                CHAT, 200, {"model": "small", "messages": MESSAGES, "thinking": True}
            )
            self.assertEqual(result["provider"], "deepseek")
            self.send.assert_called_once()
            request = self.send.call_args.args[0]
            self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(request.unredirected_hdrs["Authorization"], "Bearer stub-deepseek")
            self.assertEqual(json.loads(request.data)["thinking"], {"type": "enabled"})

    def test_deepseek_only_permission_does_not_authorize_others(self):
        for kind in ("summary", "body"):
            set_policy(
                self.fixture.source,
                kind,
                Retention(
                    storage_allowed=True,
                    export_allowed=False,
                    deepseek_summary_allowed=True if kind == "summary" else None,
                    basis="Synthetic",
                ),
                self.actor,
            )
            self.call(CHAT, 403, {"model": "large", "messages": MESSAGES})
        set_policy(
            self.fixture.source,
            "summary",
            Retention(
                storage_allowed=True,
                export_allowed=True,
                deepseek_summary_allowed=True,
                basis="Synthetic",
            ),
            self.actor,
        )
        self.call(CHAT, 403, {"model": "large", "messages": MESSAGES})
        self.send.assert_not_called()
        self.assertEqual(self.call(CHAT, 200, {"messages": MESSAGES})["provider"], "deepseek")
        self.assertEqual(
            json.loads(self.send.call_args.args[0].data)["thinking"], {"type": "disabled"}
        )

    def test_legacy_session_and_new_alias_share_member_limit(self):
        with patch.dict(os.environ, {"DP_MEMBER_SUMMARIES_PER_HOUR": "1"}):
            old = self.call(OLD, 200, {"messages": MESSAGES})
            self.assertNotIn("provider", old)
            self.assertEqual(old["model"], "internal-model-id")
            self.call(CHAT, 429, {"model": "small", "messages": MESSAGES})
            self.send.assert_called_once()

    def test_glm_extra_models_share_only_the_approved_channel_and_switch(self):
        extra = {**LAB, "id": "glm", "base_url": CONFIG["DP_GLM_BASE_URL"]}
        with patch.dict(
            os.environ, {"DP_AI_PROVIDERS_JSON": json.dumps([extra]), "DP_AI_GLM_API_KEY": "unused"}
        ):
            request = {"model": "small", "messages": MESSAGES}
            self.call(CHAT, 422, request)
            with patch.dict(os.environ, {"DP_GLM_ENABLED": "true", "GLM_API_KEY": ""}):
                self.call(CHAT, 422, request)
            with patch.dict(
                os.environ,
                {"DP_GLM_ENABLED": "true", "DP_GLM_BASE_URL": "https://different.invalid"},
            ):
                self.call(CHAT, 503, request)
            self.send.assert_not_called()
            with patch.dict(os.environ, {"DP_GLM_ENABLED": "true"}):
                self.assertEqual(self.call(CHAT, 200, request)["provider"], "glm")
                self.send.assert_called_once()
                upstream_request = self.send.call_args.args[0]
                self.assertEqual(
                    upstream_request.full_url, "https://glm.invalid/test/chat/completions"
                )
                self.assertEqual(
                    upstream_request.unredirected_hdrs["Authorization"], "Bearer stub-glm"
                )
                self.assertEqual(json.loads(upstream_request.data)["model"], "test/small-2026")

    def test_glm_only_explicit_config_and_valid_credentials(self):
        with patch.dict(os.environ, {"DP_GLM_ENABLED": "true", "GLM_API_KEY": ""}):
            self.call(CHAT, 422, {"model": "glm-5.3-flash", "messages": MESSAGES})
        self.send.assert_not_called()
        with patch.dict(
            os.environ, {"DP_GLM_ENABLED": "true", "DP_AI_DEFAULT_MODEL": "glm-5.3-flash"}
        ):
            data = self.call(CHAT, 200, {"messages": MESSAGES})
            self.assertEqual(data["provider"], "glm")
            request = self.send.call_args.args[0]
            self.assertEqual(request.full_url, "https://glm.invalid/test/chat/completions")
            self.assertEqual(request.unredirected_hdrs["Authorization"], "Bearer stub-glm")
            self.assertEqual(json.loads(request.data)["model"], "channel-variant")
            self.assertNotIn("thinking", json.loads(request.data))

    def test_no_redirect_retry_or_fallback_on_errors(self):
        headers = Message()
        headers["Retry-After"] = "7"
        for err, expected in [(302, 502), (401, 503), (402, 402), (429, 429), (503, 503)]:
            self.send.reset_mock()
            self.send.side_effect = HTTPError(LAB["base_url"], err, "private", headers, None)
            result = self.call(CHAT, expected, {"model": "small", "messages": MESSAGES})
            self.assertNotIn("private", json.dumps(result))
            if err == 429:
                self.assertEqual(self.retry_after, "7")
            self.send.assert_called_once()
        self.send.side_effect = TimeoutError()
        self.call(CHAT, 504, {"model": "small", "messages": MESSAGES})
        self.send.side_effect = lambda *a, **k: io.BytesIO(b'{"choices":[]}')
        self.call(CHAT, 502, {"model": "small", "messages": MESSAGES})
