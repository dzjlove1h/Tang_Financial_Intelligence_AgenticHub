"""Incremental live-reader checks. Synthetic platform plus fake provider; never use live keys."""

import base64
import hashlib
import json
import os
import time
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image

from app import live_material, live_reader, live_stream
from app.ai_media import Asset
from app.analysis_manifest import build_manifest
from app.db import database
from app.fusion_inputs import assemble
from app.manual_evidence import Scope
from app.storage import Retention, set_policy
from tests import check_ai_gateway as fixture
from tests import check_g3
from tests.check_deepseek_summary import sample_image
from tests.check_local_evidence import sample
from tests.manual_samples import allow, archive, response
from tests.video_samples import render


def event(text="", finish=None):
    value = {
        "choices": [
            {
                "index": 0,
                "delta": {"role": "assistant", "content": text, "reasoning_content": "private"},
                "finish_reason": finish,
            }
        ]
    }
    if finish:
        value["usage"] = {"prompt_tokens": 123, "completion_tokens": 56, "total_tokens": 179}
    return ("data: " + json.dumps(value, ensure_ascii=False) + "\n\n").encode()


TEXT = "## 一句话\n收入为120万元。"
DONE = b"data: [DONE]\n\n"


def fake(*args, **kwargs):
    return BytesIO(
        b": keep-alive\n\n"
        + event("## 一句话\n")
        + event("收入为120万元。")
        + event(finish="stop")
        + DONE
    )


class Transport(TestCase):
    def test_never_exposes_reasoning_or_provider_id(self):
        pieces = list(live_stream.parse_events(fake()))
        self.assertEqual("".join(pieces[:-1]), TEXT)
        self.assertEqual(pieces[-1].completion_tokens, 56)
        self.assertNotIn("private", repr(pieces))

    def test_reject_invalid_truncated_output(self):
        for bad in (
            event("partial") + DONE,
            event("x") + event(finish="length") + DONE,
            event("x") + event(finish="stop"),
            b"data: invalid\n",
            event(finish="stop") + DONE,
            b"data: " + b"x" * live_stream.MAX_LINE + b"\n",
            event("a" * 6001),
        ):
            with self.assertRaises(ValueError):
                list(live_stream.parse_events(BytesIO(bad)))

    def test_limit_and_replay(self):
        a = live_reader.Actor("org", "one", "member")
        op = uuid4()
        live_reader._claim(a, op)
        try:
            for key in (op, uuid4()):
                with self.assertRaises(HTTPException):
                    live_reader._claim(a, key)
        finally:
            live_reader._free(a)
        with self.assertRaises(HTTPException):
            live_reader._claim(a, op)


class LiveGallery(TestCase):
    """Exercise the zero-body path using synthetic pages, never a model or production data."""

    def setUp(self):
        row, assets = sample(20)
        self.files = {}
        pictures = []
        for index, obj in enumerate(assets, start=1):
            buf = BytesIO()
            Image.new("RGB", (32, 32), (index, 0, 0)).save(buf, "PNG")
            raw = self.files[str(index)] = buf.getvalue()
            obj["sha256"] = sha = hashlib.sha256(raw).hexdigest()
            pictures.append((sha, Asset(str(index), sha, "image/png")))
        m = build_manifest(row, list(reversed(assets)))
        scope = Scope(m, True, True, False, {})
        self.doc = live_material.Snapshot(
            scope, assemble(m, row["snapshot"], None, {}), tuple(pictures), None, True
        )
        client = self.enterContext(patch("app.ai_media.object_store.client")).return_value
        client.get_object.side_effect = lambda **args: {"Body": BytesIO(self.files[args["Key"]])}

    def test_empty_body_preserves_all_twenty_original_pages(self):
        parts, info = live_material.prepare(self.doc, self.doc.material)
        self.assertEqual((info["paragraphs"], info["images"], info["inline_images"]), (0, 20, 20))
        self.assertEqual(info["coverage"], "完整")
        self.assertEqual(len(parts), 42)
        for n in range(1, 21):
            self.assertTrue(parts[2 * n - 1]["text"].endswith(f"[[{n},{n}]]"))
            url = parts[2 * n]["image_url"]["url"]
            self.assertEqual(base64.b64decode(url.split(",", 1)[1]), self.files[str(n)])

    def test_invalid_middle_page_keeps_numbers_and_title_alone_never_suffices(self):
        self.files["9"] = b"broken"
        parts, info = live_material.prepare(self.doc, self.doc.material)
        self.assertEqual((info["images"], info["image_total"]), (19, 20))
        self.assertIn("1 张图片未纳入", info["coverage"])
        self.assertTrue(parts[17]["text"].endswith("[[10,10]]"))
        for key in self.files:
            self.files[key] = b"broken"
        self.doc.material.header["title"] = "仅有标题"
        with self.assertRaises(HTTPException) as blocked:
            live_material.prepare(self.doc, self.doc.material)
        self.assertEqual(blocked.exception.detail, "insufficient_material")


class LiveHTTP(TestCase):
    call = fixture.ArticleChatTest.call
    stop = classmethod(fixture.ArticleChatTest.stop.__func__)

    @classmethod
    def setUpClass(cls):
        class Service(TestCase):
            stop = classmethod(fixture.ArticleChatTest.stop.__func__)

        fixture.ArticleChatTest.setUpClass.__func__(cls)
        with patch.object(fixture, "app", live_reader.app):
            fixture.ArticleChatTest.setUpClass.__func__(Service)
        cls.live_port = Service.port
        cls.addClassCleanup(Service.doClassCleanups)

    def setUp(self):
        fixture.ArticleChatTest.setUp(self)
        self.send.side_effect = fake
        self.case = self.fixture
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "DP_LIVE_SUMMARY": "manual",
                    "DP_LIVE_READER_KEY": "f" * 64,
                    "DP_LIVE_READER_ACCOUNT": f"{self.actor.org_id}/{self.actor.user_id}",
                    "DP_LIVE_VIDEO": "true",
                    "DP_GLM_ENABLED": "true",
                    "DP_GLM_MODEL": "glm-5.3-flash",
                    "DP_MM_MODE": "off",
                    "DP_MM_ALLOWLIST": "",
                    "DP_MM_ALLOW_PAID": "false",
                },
            )
        )
        self.route = f"/v1/contents/{self.case.content}/versions/1/summary/stream"
        self.local = {
            "Content-Type": "application/json",
            "X-Live-Key": "f" * 64,
            "X-Live-Reader": "local",
        }

    def invoke(self, body=None, status=200, headers=None, route=None):
        client = HTTPConnection("127.0.0.1", self.live_port, timeout=10)
        try:
            client.request(
                "POST",
                route or self.route,
                json.dumps(
                    body if body is not None else {"action": "generate", "request_id": str(uuid4())}
                ),
                headers if headers is not None else self.local,
            )
            res = client.getresponse()
            raw = res.read()
            self.assertEqual(res.status, status, raw[:220])
            if status == 200:
                self.assertIn("no-store", res.getheader("Cache-Control"))
            if res.getheader("Content-Type").startswith("application/x-ndjson"):
                return [json.loads(line) for line in raw.splitlines()]
            return json.loads(raw)
        finally:
            client.close()

    def test_empty_publication_live_once_and_no_records(self):
        request = {"action": "generate", "request_id": str(uuid4())}
        self.assertIsNone(self.case.read()["summary"])
        events = self.invoke(request)
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "delta"), TEXT)
        self.assertEqual(events[-1]["type"], "done", events)
        self.assertEqual(events[-1]["summary_sha256"], hashlib.sha256(TEXT.encode()).hexdigest())
        payload = json.loads(self.send.call_args.args[0].data)
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertIn("120", payload["messages"][-1]["content"])
        self.assertEqual(payload["thinking"]["type"], "disabled")
        self.assertNotIn("private", repr(events))
        check = {"action": "verify", "receipt": events[-1]["receipt"]}
        self.assertEqual(self.invoke(check)["summary_sha256"], events[-1]["summary_sha256"])
        self.invoke(request, 409)
        with patch("app.live_reader.time.time", return_value=time.time() + 3601):
            self.invoke(check, 409)
        self.send.assert_called_once()
        self.assertEqual(self.case.read()["processing_status"], "unprocessed")
        with database() as db:
            for table in (
                "content_processing_runs",
                "analysis_manifests",
                "summary_revisions",
                "speech_jobs",
            ):
                db.execute(
                    f"SELECT 1 FROM data.{table} WHERE content_id=%s", (str(self.case.content),)
                )
                self.assertIsNone(db.fetchone(), table)

    def test_member_csrf_and_wrong_session(self):
        headers = {
            **self.headers,
            **self.local,
            "Origin": f"http://127.0.0.1:{self.live_port}",
            "X-Live-Reader": "member",
            "X-Session-Id": self.call("/v1/auth/session", 200)["session_id"],
        }
        self.invoke(status=403, headers={**headers, "X-CSRF-Token": "other"})
        self.invoke(status=401, headers={**headers, "X-Session-Id": str(uuid4())})
        self.send.assert_not_called()
        events = self.invoke(headers=headers)
        self.assertEqual(events[-1]["type"], "done", events)
        self.invoke({"action": "verify", "receipt": events[-1]["receipt"]}, 409)
        self.send.assert_called_once()

    def test_no_implicit_actor_client_text_version_or_media_inputs(self):
        self.invoke(headers={"Content-Type": "application/json"}, status=403)
        self.invoke(status=401, headers={**self.local, "Origin": "https://invalid.example"})
        self.invoke(status=404, route=self.route.replace("/1/", "/2/"))
        for field in ["text", "article", "model", "images", "url", "refresh"]:
            self.invoke({"action": "generate", "request_id": str(uuid4()), field: "untrusted"}, 422)
        with patch.dict(os.environ, {"DP_LIVE_SUMMARY": "off"}):
            self.invoke(status=403)
        self.send.assert_not_called()

    def test_denied_no_egress(self):
        set_policy(
            self.case.source,
            "summary",
            Retention(storage_allowed=True, export_allowed=False, basis="isolated no cloud"),
            self.actor,
        )
        self.invoke(status=403)
        self.send.assert_not_called()

    def test_cannot_use_receipt_after_policy_change(self):
        token = self.invoke()[-1]["receipt"]
        allow(self.case, "image")
        self.invoke({"action": "verify", "receipt": token}, 409)
        self.send.assert_called_once()

    def test_x_summary_disabled_stops_before_media_access(self):
        for kind in ("image", "transcript"):
            allow(self.case, kind)
        archive(self.case, sample_image())
        set_policy(
            self.case.source,
            "summary",
            Retention(storage_allowed=False, export_allowed=False, basis="合成 X 不允许摘要"),
            self.actor,
        )
        with patch("app.ai_media.get_asset") as get_asset:
            reply = self.invoke(status=403)
        self.assertEqual(reply["detail"], "retention_not_allowed")
        self.send.assert_not_called()
        get_asset.assert_not_called()

    def test_x_dedicated_summary_uses_body_and_image_without_sending_video(self):
        self.video()
        allow(self.case, "image", export=False)
        archive(self.case, sample_image())
        set_policy(
            self.case.source,
            "summary",
            Retention(
                storage_allowed=True,
                export_allowed=False,
                deepseek_summary_allowed=True,
                basis="合成 X 仅允许专用摘要",
            ),
            self.actor,
        )
        with patch("app.ai_media.clip_bytes") as clip, patch("app.ai_media.reader_visual") as glm:
            events = self.invoke()
        self.assertEqual(events[-1]["type"], "done")
        info = next(e for e in events if e["type"] == "material")
        self.assertEqual((info["images"], info["videos"], info["video_total"]), (1, 0, 1))
        self.assertIn("视频没有可用证据", info["coverage"])
        parts = json.loads(self.send.call_args.args[0].data)["messages"][-1]["content"]
        self.assertIn("120", parts[0]["text"])
        self.assertIn('"来源":"X"', parts[0]["text"])
        self.assertEqual([p["type"] for p in parts if p["type"] != "text"], ["image_url"])
        self.assertIsNone(self.case.read()["summary"])
        clip.assert_not_called()
        glm.assert_not_called()
        self.send.assert_called_once()

    def missing_x_policy(self):
        # Reproduce a local-reading subscription in the disposable acceptance DB only.
        self.enterContext(patch.dict(os.environ, {"DP_LIVE_X_ONCE": "deepseek"}))
        allow(self.case, "body", export=False)
        with patch.dict(os.environ, {"PGUSER": "postgres"}), database() as db:
            db.execute(
                "DELETE FROM data.retention_policies WHERE source_id=%s AND kind='summary'",
                (str(self.case.source),),
            )
            self.assertEqual(db.rowcount, 1)

    def propose(self, headers=None):
        request = {"action": "generate", "request_id": str(uuid4())}
        with (
            patch("app.ai_media.read_image") as raw,
            patch("app.live_reader.charge_member") as charge,
            patch("app.manual_evidence.hits") as cached,
        ):
            (proposal,) = self.invoke(request, headers=headers)
        self.assertEqual(proposal["type"], "consent")
        self.assertEqual(proposal["version"], 1)
        charge.assert_not_called()
        raw.assert_not_called()
        cached.assert_not_called()
        self.send.assert_not_called()
        return {**request, "request_id": proposal["confirm_id"]}, proposal["images"]

    def test_x_missing_policy_requires_opt_in_and_signed_single_use(self):
        self.missing_x_policy()
        allow(self.case, "image", export=False)
        archive(self.case, sample_image())
        with patch.dict(os.environ, {"DP_LIVE_X_ONCE": "off"}):
            self.invoke(status=403)
        with patch("app.ai_media.reader_visual") as glm:
            confirm, n = self.propose()
            self.assertEqual(n, 1)
            self.invoke({**confirm, "request_id": "00000000-0000-8000-8000-000000000000"}, 409)
            self.invoke({**confirm, "ticket": "forged"}, 422)
            self.invoke({**confirm, "action": "verify"}, 422)
            self.invoke({**confirm, "video": True}, 422)
            self.send.assert_not_called()
            events = self.invoke(confirm)
            self.assertEqual(events[-1]["type"], "done")
            self.assertEqual(events[1]["inline_images"], 1)
            self.invoke(confirm, 409)
            receipt = {"action": "verify", "receipt": events[-1]["receipt"]}
            self.invoke(receipt)
            with patch.dict(os.environ, {"DP_LIVE_X_ONCE": "off"}):
                self.invoke(receipt, 403)
            glm.assert_not_called()
        self.send.assert_called_once()
        payload = json.loads(self.send.call_args.args[0].data)
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertIn("120", payload["messages"][-1]["content"][0]["text"])
        self.assertIsNone(self.case.read()["summary"])
        with database() as db:
            db.execute(
                "SELECT kind FROM data.retention_policies WHERE source_id=%s ORDER BY kind",
                (str(self.case.source),),
            )
            self.assertEqual([r["kind"] for r in db.fetchall()], ["body", "image"])

    def test_x_no_ticket_after_expiry_material_change_or_explicit_denial(self):
        self.missing_x_policy()
        confirm, n = self.propose()
        self.assertEqual(n, 0)
        with patch("app.live_reader.CONSENT_WINDOW", 0):
            self.invoke(confirm, 409)
        allow(self.case, "image", export=False)
        self.invoke(confirm, 409)
        confirm, _ = self.propose()
        set_policy(
            self.case.source,
            "summary",
            Retention(storage_allowed=False, basis="拒绝摘要"),
            self.actor,
        )
        self.invoke(confirm, 403)
        self.invoke(status=403)
        allow(self.case, "summary", export=False)
        self.assertEqual(self.invoke(status=403)["detail"], "summary_export_denied")
        allow(self.case, "body")
        allow(self.case, "summary")
        # Even a later standing grant cannot convert an old confirmation into a new call.
        self.invoke(confirm, 409)
        self.send.assert_not_called()

    def test_x_consent_session_and_organization_admin_required(self):
        self.missing_x_policy()
        with patch.dict(os.environ, {"PGUSER": "postgres"}), database() as db:
            db.execute(
                "UPDATE data.sources SET scope='organization',owner_id=NULL WHERE id=%s",
                (str(self.case.source),),
            )
        headers = {
            **self.headers,
            **self.local,
            "Origin": f"http://127.0.0.1:{self.live_port}",
            "X-Live-Reader": "member",
            "X-Session-Id": self.call("/v1/auth/session", 200)["session_id"],
        }
        confirm, _ = self.propose(headers)
        self.invoke(confirm, 409)
        self.invoke(confirm, 403, headers={**headers, "X-CSRF-Token": "no"})
        with patch.dict(os.environ, {"PGUSER": "postgres"}), database() as db:
            db.execute(
                "UPDATE identity.memberships SET role='member' WHERE org_id=%s AND user_id=%s",
                (self.actor.org_id, self.actor.user_id),
            )
        self.invoke(status=403)
        self.invoke(confirm, 403)
        self.send.assert_not_called()

    def test_x_denied_originals_stay_out_and_body_revocation_blocks(self):
        self.missing_x_policy()
        allow(self.case, "image", export=False)
        archive(self.case, sample_image())
        set_policy(
            self.case.source,
            "transcript",
            Retention(storage_allowed=False, basis="拒绝分析"),
            self.actor,
        )
        confirm, n = self.propose()
        self.assertEqual(n, 0)
        set_policy(
            self.case.source, "body", Retention(storage_allowed=False, basis="停止阅读"), self.actor
        )
        self.invoke(confirm, 403)
        self.invoke(status=403)
        self.send.assert_not_called()

    def test_x_video_proposal_is_bound_to_glm_and_ds_routes(self):
        self.missing_x_policy()
        allow(self.case, "image", export=False)
        archive(self.case, sample_image())
        allow(self.case, "video", export=False)
        with TemporaryDirectory() as tmp:
            archive(
                self.case,
                render(
                    Path(tmp) / "sample.mp4", audio="sine=frequency=330", subs=True
                ).read_bytes(),
                "video",
            )
        request = {"action": "generate", "request_id": str(uuid4())}
        with patch("app.ai_media.clip_bytes") as clip:
            (text_only,) = self.invoke(request)
            self.assertEqual(text_only["visual_ms"], 0)
            self.enterContext(patch.dict(os.environ, {"DP_LIVE_X_ONCE": "deepseek_glm"}))
            self.invoke({**request, "request_id": text_only["confirm_id"]}, 409)
            (plan,) = self.invoke(request)
            self.assertEqual(
                (plan["images"], plan["visual_ms"], plan["reused_videos"], plan["video_mode"]),
                (1, None, 0, "original_mp4"),
            )
            clip.assert_not_called()
            self.send.assert_not_called()
        confirm = {**request, "request_id": plan["confirm_id"]}
        reply = response(
            json.dumps(
                {
                    "events": [
                        dict(
                            kind="caption",
                            start_ms=50,
                            end_ms=650,
                            text="图表字幕",
                            quality="candidate",
                        )
                    ]
                }
            )
        )
        with patch("app.ai_media.request_json", return_value=reply) as glm:
            events = self.invoke(confirm)
            self.assertEqual(events[-1]["type"], "done")
            self.assertEqual(
                [r["model"] for r in events[-1]["usage"]], ["glm-5.3-flash", "deepseek-flash"]
            )
            material = next(e for e in events if e["type"] == "material")
            self.assertEqual((material["images"], material["videos"]), (1, 1))
            self.assertIn("视频语音未覆盖", material["coverage"])
            self.assertTrue(material["video_input"]["captions"])
            self.assertFalse(material["video_input"]["speech"])
            self.invoke(confirm, 409)
            glm.assert_called_once()
            payload = glm.call_args.args[2]["messages"][0]["content"]
            self.assertEqual([p["type"] for p in payload], ["video_url", "text"])
            self.assertNotIn("测试甲公司", payload[1]["text"])
        self.send.assert_called_once()
        parts = json.loads(self.send.call_args.args[0].data)["messages"][-1]["content"]
        self.assertIn("图表字幕", parts[0]["text"])
        self.assertIn("120", parts[0]["text"])
        self.assertEqual([p["type"] for p in parts if p["type"] != "text"], ["image_url"])

    def test_x_consent_reuses_permitted_prior_instead_of_sending_clip(self):
        self.missing_x_policy()
        self.video()
        check_g3.VisualTest.transcript(self, "授权转写", [("speech", 4000, 7000, "授权转写")])
        request = {"action": "generate", "request_id": str(uuid4())}
        with (
            patch.dict(os.environ, {"DP_LIVE_X_ONCE": "deepseek_glm"}),
            patch("app.ai_media.reader_visual") as glm,
            patch("app.ai_media.clip_bytes") as clip,
        ):
            (plan,) = self.invoke(request)
            self.assertEqual((plan["visual_ms"], plan["reused_videos"]), (0, 1))
            events = self.invoke({**request, "request_id": plan["confirm_id"]})
            self.assertEqual(events[-1]["type"], "done")
            self.assertIn(
                "授权转写", json.loads(self.send.call_args.args[0].data)["messages"][-1]["content"]
            )
            clip.assert_not_called()
            glm.assert_not_called()
        self.send.assert_called_once()

    def test_image_uses_original_no_second_model(self):
        for kind in ("image", "transcript"):
            allow(self.case, kind)
        archive(self.case, sample_image())
        events = self.invoke()
        info = next(e for e in events if e["type"] == "material")
        self.assertEqual(info["inline_images"], 1)
        self.assertEqual(info["images"], 1)
        self.send.assert_called_once()
        payload = json.loads(self.send.call_args.args[0].data)
        image = payload["messages"][-1]["content"][-2]
        self.assertTrue(image["image_url"]["url"].startswith("data:image/png;base64,"))

    def video(self, duration=3, audio="sine=frequency=330"):
        for kind in ("video", "transcript"):
            allow(self.case, kind)
        with TemporaryDirectory() as tmp:
            raw = render(
                Path(tmp) / "sample.mp4", duration=duration, audio=audio, subs=True
            ).read_bytes()
        self.original = raw
        self.ref = live_reader.ai_media.VideoRef(
            **archive(self.case, raw, "video"), start_ms=0, end_ms=2800
        )

    def test_reuse_prior_zero_video_calls(self):
        self.video()
        check_g3.VisualTest.transcript(
            self,
            "既有语音",
            [("speech", 4000, 7000, "既有语音"), ("frame", 6200, 6200, "画面指标")],
        )
        with patch("app.ai_media.clip_bytes", side_effect=AssertionError("prior")):
            events = self.invoke()
        self.assertEqual(events[-1]["type"], "done", events)
        payload = json.loads(self.send.call_args.args[0].data)
        self.assertIn("既有语音", str(payload))
        self.assertIn("视频00:04", str(payload))
        self.send.assert_called_once()

    def confirm_original(self):
        with (
            patch("app.video_probe.archived_video") as read,
            patch("app.live_reader.charge_member") as charge,
        ):
            (plan,) = self.invoke()
        read.assert_not_called()
        charge.assert_not_called()
        self.assertEqual(plan["type"], "consent")
        self.assertEqual(plan["video_mode"], "original_mp4")
        self.assertIsNone(plan["visual_ms"])
        return {"action": "generate", "request_id": plan["confirm_id"]}

    def test_glm_original_bytes_timestamps_and_only_derived_text_to_deepseek(self):
        self.video(duration=40)
        confirm = self.confirm_original()
        reply = response(
            json.dumps(
                {
                    "audio_access": "heard",
                    "events": [
                        dict(
                            kind="caption",
                            start_ms=500,
                            end_ms=1500,
                            text="可见字幕",
                            quality="candidate",
                        ),
                        dict(
                            kind="speech",
                            start_ms=500,
                            end_ms=1500,
                            text="可见字幕",
                            quality="candidate",
                        ),
                        dict(
                            kind="scene",
                            start_ms=21000,
                            end_ms=23000,
                            text="中段图表",
                            quality="candidate",
                        ),
                        dict(
                            kind="speech",
                            start_ms=38000,
                            end_ms=40000,
                            text="片尾口播",
                            quality="candidate",
                        ),
                        dict(
                            kind="scene",
                            start_ms=51000,
                            end_ms=52000,
                            text="越界内容",
                            quality="candidate",
                        ),
                    ],
                }
            )
        )
        with (
            patch("app.ai_media.request_json", return_value=reply) as glm,
            patch("app.ai_media.clip_bytes", side_effect=AssertionError("clip")),
        ):
            events = self.invoke(confirm)
            self.invoke(confirm, 409)
        self.assertEqual(events[-1]["type"], "done", events)
        self.assertEqual(
            [row["model"] for row in events[-1]["usage"]], ["glm-5.3-flash", "deepseek-flash"]
        )
        glm.assert_called_once()
        payload = glm.call_args.args[2]
        self.assertEqual(payload["model"], "glm-5.3-flash")
        video, prompt = payload["messages"][0]["content"]
        prefix, encoded = video["video_url"]["url"].split(",", 1)
        self.assertEqual(prefix, "data:video/mp4;base64")
        self.assertEqual(base64.b64decode(encoded, validate=True), self.original)
        self.assertIn("完整视频", prompt["text"])
        self.assertNotIn("无声财经", prompt["text"])
        info = next(e for e in events if e["type"] == "material")
        self.assertEqual(
            info["video_input"],
            dict(mode="original_mp4", audio_track=True, speech=True, captions=True, visual=True),
        )
        self.assertEqual(info["reused_videos"], 0)
        self.send.assert_called_once()
        text = json.loads(self.send.call_args.args[0].data)["messages"][-1]["content"]
        self.assertEqual(text.count("可见字幕"), 1)
        for expected in ("中段图表", "片尾口播", "视频00:21", "视频00:38"):
            self.assertIn(expected, text)
        for forbidden in ("越界内容", "video_url", "静音画面"):
            self.assertNotIn(forbidden, text)

    def test_bad_event_does_not_discard_good_video_evidence(self):
        self.video()
        scene = dict(kind="scene", start_ms=40, end_ms=900, text="可用画面", quality="candidate")
        reply = response(
            json.dumps(
                {
                    "audio_access": "uncertain",
                    "events": [
                        {**scene, "quality": "maybe", "text": "错误字段"},
                        {**scene, "kind": "speech", "text": "听不到的语音"},
                        {**scene, "start_ms": "0", "text": "字符串时间"},
                        {**scene, "extra": True, "text": "其他字段"},
                        scene,
                    ],
                }
            )
        )
        with patch("app.ai_media.request_json", return_value=reply) as glm:
            events = self.invoke(self.confirm_original())
        glm.assert_called_once()
        info = next(e for e in events if e["type"] == "material")
        self.assertTrue(info["video_input"]["visual"])
        self.assertFalse(info["video_input"]["speech"])
        self.assertEqual(info["videos"], 1)
        text = json.loads(self.send.call_args.args[0].data)["messages"][-1]["content"]
        self.assertIn("可用画面", text)
        for forbidden in ("错误字段", "听不到的语音", "字符串时间", "其他字段"):
            self.assertNotIn(forbidden, text)

    def test_invalid_glm_envelope_is_disclosed_without_retry_or_raw_output(self):
        self.video()
        reply = response('{"events":[],"events":[{"text":"上游私有内容"}]}')
        with patch("app.ai_media.request_json", return_value=reply) as glm:
            events = self.invoke(self.confirm_original())
        glm.assert_called_once()
        info = next(e for e in events if e["type"] == "material")
        self.assertIn("视频结果格式无效", info["coverage"])
        self.assertEqual(info["videos"], 0)
        self.assertNotIn("上游私有内容", json.dumps(events, ensure_ascii=False))
        self.assertEqual(events[-1]["type"], "done")

    def test_no_audio_track_never_promotes_model_speech(self):
        self.video(audio=None)
        reply = response(
            json.dumps(
                {
                    "audio_access": "heard",
                    "events": [
                        dict(
                            kind="speech",
                            start_ms=0,
                            end_ms=900,
                            text="虚构语音",
                            quality="candidate",
                        ),
                        dict(
                            kind="screen_text",
                            start_ms=50,
                            end_ms=250,
                            text="图表数据",
                            quality="candidate",
                        ),
                    ],
                }
            )
        )
        with patch("app.ai_media.request_json", return_value=reply):
            events = self.invoke(self.confirm_original())
        info = next(e for e in events if e["type"] == "material")
        self.assertIn("原视频无音轨", info["coverage"])
        self.assertFalse(info["video_input"]["speech"])
        self.assertNotIn(
            "虚构语音", json.loads(self.send.call_args.args[0].data)["messages"][-1]["content"]
        )
        self.assertTrue(info["video_input"]["visual"])

    def test_oversize_original_does_not_send_a_clip(self):
        self.video()
        with (
            patch("app.live_video.MAX_BYTES", len(self.original) - 1),
            patch("app.ai_media.request_json") as glm,
            patch("app.ai_media.clip_bytes") as clip,
        ):
            events = self.invoke(self.confirm_original())
        self.assertEqual(events[-1]["type"], "done")
        info = next(e for e in events if e["type"] == "material")
        self.assertIn("原视频未能解析", info["coverage"])
        glm.assert_not_called()
        clip.assert_not_called()
        self.send.assert_called_once()

    def test_original_approval_revoked_before_dispatch(self):
        self.video()
        confirm = self.confirm_original()
        with (
            patch.dict(os.environ, {"DP_LIVE_VIDEO": "false"}),
            patch("app.ai_media.request_json") as glm,
        ):
            self.invoke(confirm, 409)
        glm.assert_not_called()
        self.send.assert_not_called()

    def test_media_timeout_preserves_body_and_discloses_gap(self):
        self.video()
        with patch("app.video_probe.probe", side_effect=TimeoutExpired("ffprobe", 30)):
            events = self.invoke(self.confirm_original())
        self.assertEqual(events[-1]["type"], "done")
        info = next(e for e in events if e["type"] == "material")
        self.assertEqual((info["videos"], info["video_total"]), (0, 1))
        self.assertIn("视频没有可用证据", info["coverage"])
        self.assertIsNone(info["visual_model"])
        self.send.assert_called_once()

    def test_insufficient_or_revoked_evidence(self):
        doc = live_material.snapshot(self.actor, self.case.content, 1)
        doc.material.units.clear()
        with self.assertRaises(HTTPException):
            live_material.prepare(doc, doc.material)
        self.send.assert_not_called()

    def test_provider_cutoff_never_succeeds_or_retries(self):
        self.send.side_effect = lambda *args, **kw: BytesIO(event("half"))
        events = self.invoke()
        self.assertEqual(events[-1], {"type": "error", "code": "incomplete_summary"})
        self.send.assert_called_once()
        self.assertIsNone(self.case.read()["summary"])
