"""Read-only business smoke through the local member gateway. Logins are always real."""

import argparse
import base64
import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path


class Device:
    def __init__(self, port: int = 4180):
        self.port = port
        self.headers = {"Origin": f"http://localhost:{port}", "Content-Type": "application/json"}

    def request(self, path: str, payload=None, expected=200, method=None, headers=None):
        """Exercise one same-origin call. Never include response bodies in errors."""
        connection = HTTPConnection("localhost", self.port, timeout=120)
        body = json.dumps(payload).encode() if payload is not None else None
        connection.request(
            method or ("POST" if body else "GET"), path, body, {**self.headers, **(headers or {})}
        )
        reply = connection.getresponse()
        data = reply.read()
        connection.close()
        if reply.status != expected or reply.getheader("X-Reader-Gateway") != "1":
            raise AssertionError(
                (path.split("?")[0], expected, reply.status, reply.getheader("X-Request-ID"))
            )
        cookie = reply.getheader("Set-Cookie")
        if cookie:
            assert "HttpOnly" in cookie
            self.headers["Cookie"] = cookie.split(";")[0]
        media = reply.getheader("Content-Type", "")
        if "ndjson" in media:
            return [json.loads(line) for line in data.splitlines() if line.strip()]
        if data and "application/json" in media:
            return json.loads(data)
        return data

    def login(self, code, login, password, device, expected=200):
        """Use a fresh cookie jar for every simulated device."""
        result = self.request(
            "/v1/auth/login",
            dict(org_code=code, login=login, password=password, device_label=device),
            expected,
        )
        if expected == 200:
            self.headers.update(
                {"X-CSRF-Token": result["csrf_token"], "X-Session-ID": result["session_id"]}
            )
        return result

    def inventory(self, sources, articles):
        """Enumerate every page, checking distinct IDs and current versions."""
        visible = self.request("/v1/sources")
        public = {s["id"] for s in visible if s["scope"] == "organization" and not s["owner_id"]}
        assert len(public) == sources
        page = "/v1/contents?limit=100"
        items = {}
        while True:
            result = self.request(page)
            for item in result["items"]:
                assert item["id"] not in items
                items[item["id"]] = item
            if not result["next_cursor"]:
                break
            page = "/v1/contents?limit=100&cursor=" + result["next_cursor"]
        assert len(items) == articles, len(items)
        return public, items


def verify(path: Path, sources: int, articles: int, audio: bool) -> None:
    """Check live enterprise visibility, distinct identities, summary and optional local Qwen playback."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    code = lines[0].split()[-1]
    passwords = {line.split("\t")[0]: line.split("\t")[-1] for line in lines[2:]}
    guest = Device()
    guest.request("/v1/sources", expected=401)
    guest.request(
        "/v1/contents", expected=401, headers={"X-User-ID": "operator", "X-Role": "admin"}
    )
    guest.request("/bridge/summary/stream", {}, 401)
    guest.request("/bridge/tts/stream", {}, 401)
    guest.login(code, "former.zhou", passwords["former.zhou"], "account-check", 401)
    admin, a, b, pc = Device(), Device(), Device(), Device()
    logged = []
    try:
        identities = []
        for device, name, label in [
            (admin, "demo.admin", "PC"),
            (a, "reader.chen", "手机"),
            (b, "reader.lin", "PC"),
            (pc, "reader.chen", "PC"),
        ]:
            identity = device.login(code, name, passwords[name], "012 · " + label)
            logged.append(device)
            assert identity["role"] == ("admin" if name == "demo.admin" else "member")
            identities.append(identity)
        assert len({r["user_id"] for r in identities}) == 3
        assert identities[1]["user_id"] == identities[3]["user_id"]
        assert len({r["session_id"] for r in identities}) == 4
        assert len(admin.request("/v1/admin/members")["items"]) >= 5
        a.request("/v1/admin/members", expected=403)
        b.request("/v1/admin/audit-events", expected=403)
        assert pc.request("/v1/me") == a.request("/v1/me")
        b.request("/v1/auth/sessions/" + identities[1]["session_id"], expected=404, method="DELETE")
        first, items = a.inventory(sources, articles)
        second, others = b.inventory(sources, articles)
        assert first == second
        assert {i: r["version"] for i, r in items.items()} == {
            i: r["version"] for i, r in others.items()
        }
        sample = next(r for r in items.values() if r.get("summary_status") == "succeeded")
        article, version = sample["id"], sample["version"]
        path = f"/v2/contents/{article}/versions/{version}"
        detail = a.request(path)
        assert detail["content_blocks"] and detail == b.request(path) == pc.request(path)
        published = a.request(f"/v1/contents/{article}/versions/{version}/processing")["summary"]
        payload = dict(content_id=article, version=version)
        a.request("/bridge/summary/stream", payload, 403, headers={"X-CSRF-Token": "invalid"})
        events = b.request("/bridge/summary/stream", payload)
        assert "".join(e["text"] for e in events if e["type"] == "delta") == published
        assert events[-1]["summary_sha256"] == hashlib.sha256(published.encode()).hexdigest()
        print(
            f"PASS enterprise: {sources} public sources, {articles} distinct articles; two readers, admin, disabled, phone + PC, v2 detail and published summary"
        )
        if audio:
            a.request(
                "/bridge/tts/stream",
                dict(voice="Serena", text="独立会话检查", interrupt=True),
                expected=403,
            )
            stream = a.request(
                "/bridge/tts/stream",
                dict(voice="Serena", text="今天的财经资讯已准备好。", interrupt=False),
            )
            count = sum(
                len(base64.b64decode(e["audio_base64"], validate=True))
                for e in stream
                if e["type"] == "audio"
            )
            assert count > 100 and any(e["type"] == "completed" for e in stream)
            print("PASS local authenticated Qwen stream, PCM bytes", count)
        pc.request("/v1/auth/sessions/" + identities[1]["session_id"], method="DELETE")
        logged.remove(a)
        a.request("/v1/contents", expected=401)
        pc.request("/v1/auth/session")
        print("PASS remote sign-out and no fallback to preview")
    finally:
        for device in logged:
            device.request("/v1/auth/logout", {})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--credentials", type=Path, default=Path(".local/012-accounts/模拟账号.txt")
    )
    parser.add_argument("--sources", type=int, default=95)
    parser.add_argument("--articles", type=int, default=864)
    parser.add_argument("--audio", action="store_true")
    args = parser.parse_args()
    verify(args.credentials, args.sources, args.articles, args.audio)
