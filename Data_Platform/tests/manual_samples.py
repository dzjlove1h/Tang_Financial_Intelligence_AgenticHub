"""Synthetic data only. Never accept a production connection or real provider key."""

import base64
import hashlib
import os
from unittest.mock import patch

from app.storage import Asset, Retention, put_object, set_policy
from tests import check_deepseek_summary as fixture

ENV = {
    "DP_MM_MODE": "manual_allowlist",
    "DP_MM_ALLOW_PAID": "true",
    "DP_MM_MEDIA_API": "true",
    "DP_MM_AUTO_UPGRADE": "false",
    "DP_MM_NATIVE_VIDEO": "true",
    "DP_MM_ARTICLE_CNY": "2",
    "DP_MM_DAILY_CNY": "10",
    "DEEPSEEK_API_KEY": "fixture",
    "GLM_API_KEY": "fixture",
    "DP_GLM_BASE_URL": "https://glm.invalid/test",
    "DP_GLM_ENABLED": "true",
    "DP_AI_PROVIDERS_JSON": "[]",
}


def response(text="仅供测试", reason="stop"):
    return {
        "choices": [{"finish_reason": reason, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 102, "completion_tokens": 35, "total_tokens": 137},
    }


def allow(case, kind, export=True):
    set_policy(
        case.source,
        kind,
        Retention(storage_allowed=True, export_allowed=export, basis="合成手动验收"),
        case.actor,
    )


def prepare(test, *, image=True):
    if not (
        os.getenv("DP_AI_TEST_ISOLATED") == "1"
        and os.getenv("PGHOST") == "db"
        and os.getenv("DP_ENV") == "local"
        and os.getenv("SUMMARY_TEST_LIVE") == "0"
    ):
        raise RuntimeError("isolated fixtures only")
    test.enterContext(patch.dict(os.environ, ENV))
    test.send = test.enterContext(patch("app.ai_media.request_json", return_value=response()))
    case = fixture.SummaryTest()
    case.setUp()
    for kind in ("image", "transcript", "video"):
        allow(case, kind)
    test.case = case
    test.enterContext(
        patch.dict(
            os.environ, {"DP_MM_ALLOWLIST": f"{case.source}/{case.content}/1", "PGUSER": "dp_app"}
        )
    )
    if image:
        test.ref = archive(case, fixture.sample_image())


def archive(case, raw, kind="image"):
    item = put_object(
        case.source,
        Asset(
            content_id=case.content,
            version=1,
            kind=kind,
            media_type="image/png" if kind == "image" else "video/mp4",
            data=base64.b64encode(raw).decode(),
        ),
        case.actor,
    )
    return {"object_id": str(item["id"]), "type": kind, "sha256": hashlib.sha256(raw).hexdigest()}
