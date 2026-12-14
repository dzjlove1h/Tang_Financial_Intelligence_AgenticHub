"""Cross-project smoke: real member login, PC controls and three same-origin SSE gateways."""

import json
import os
import secrets
import socket
import subprocess
import time
from contextlib import ExitStack
from http.client import HTTPConnection
from pathlib import Path

from playwright.sync_api import sync_playwright

SCRIPTS = Path(__file__).resolve().parents[2] / "Knowledge&Community" / "scripts"


def _port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _gateway(stack, name, port, **env):
    proc = stack.enter_context(
        subprocess.Popen(
            ["node", str(SCRIPTS / f"serve-{name}.mjs")],
            stdout=subprocess.DEVNULL,
            env={**os.environ, **env},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    )
    stack.callback(proc.terminate)
    for _ in range(60):
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    raise RuntimeError(f"{name} gateway did not start")


def _account():
    password = secrets.token_urlsafe()
    login = "flash" + secrets.token_hex(5)
    code = """import hashlib,os,sys
from app.cutover import bootstrap
from app.identity import provision
from app.db import database
org=os.environ['DP_FLASH_ORG_ID']
with database() as db:
 db.execute('SELECT name FROM identity.organizations WHERE id=%s',(org,))
 name=db.fetchone()['name']
key=provision(name,'Flash proxy fixture','admin')
with database() as db:
 db.execute('SELECT user_id FROM identity.memberships WHERE key_hash=%s',(hashlib.sha256(key.encode()).hexdigest(),))
 user=db.fetchone()['user_id']
bootstrap(org,user,'flash-fixture',sys.argv[1],'Fixture',sys.stdin.read())
"""
    subprocess.run(
        [
            "docker",
            "compose",
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "migrate",
            "python",
            "-c",
            code,
            login,
        ],
        input=password.encode(),
        check=True,
        timeout=60,
    )
    return dict(
        org_code="flash-fixture", login=login, password=password, device_label="flash acceptance"
    )


def _read(port, headers, path):
    with ExitStack() as stack:
        conn = HTTPConnection("127.0.0.1", port, timeout=12)
        stack.callback(conn.close)
        conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        assert reply.status == 200, (port, path, reply.status)
        if "/stream" in path:
            assert reply.headers.get_content_type() == "text/event-stream"
            assert reply.headers["X-Accel-Buffering"] == "no"
            for line in reply:
                if line.startswith(b"data: "):
                    return json.loads(line[6:])
                if line.startswith(b": heartbeat"):
                    break
            raise AssertionError("No replay")
        return json.load(reply)


def main() -> None:
    """Run after check_flash against its ephemeral synthetic DB only. Assert API/proxy parity."""
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").startswith(
        "tang-acceptance-flash015-fixture"
    ):
        raise RuntimeError("dedicated fixture project required")
    base = os.environ["TEST_BASE_URL"]
    assert base.startswith("http://127.0.0.1:")
    account = _account()
    pc, mobile, members = _port(), _port(), _port()
    with ExitStack() as stack:
        _gateway(
            stack,
            "pc",
            pc,
            PC_PORT=str(pc),
            PC_API_TOKEN=os.environ["FLASH_TEST_TOKEN"],
            DATA_PLATFORM_URL=base,
        )
        _gateway(
            stack,
            "mobile",
            mobile,
            MOBILE_PORT=str(mobile),
            MOBILE_PREVIEW_TOKEN=os.environ["FLASH_MEMBER"],
            DATA_PLATFORM_URL=base,
            MOBILE_LIVE_RELOAD="0",
        )
        _gateway(
            stack,
            "members",
            members,
            MEMBER_PORT=str(members),
            MEMBER_LOCAL="1",
            MEMBER_UPSTREAM=base,
        )
        member = {
            "Host": f"localhost:{members}",
            "Origin": f"http://localhost:{members}",
            "Content-Type": "application/json",
        }
        conn = HTTPConnection("127.0.0.1", members, timeout=15)
        conn.request("POST", "/v1/auth/login", json.dumps(account), headers=member)
        answer = conn.getresponse()
        assert answer.status == 200, answer.status
        member["Cookie"] = answer.headers["Set-Cookie"].split(";")[0]
        answer.read()
        conn.close()
        latest = _read(pc, {}, "/v1/flash-news")
        last = latest["event_cursor"]
        assert last > 1
        for port, headers in ((pc, {}), (mobile, {}), (members, member)):
            assert _read(port, headers, "/v1/flash-news") == latest
            event = _read(
                port, {**headers, "Last-Event-ID": str(last - 1)}, "/v1/flash-news/stream?after=0"
            )
            assert event["event_id"] == last
        driver = stack.enter_context(sync_playwright())
        browser = driver.chromium.launch(headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda e: errors.append(type(e).__name__))
        page.goto(f"http://127.0.0.1:{pc}/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("[data-platform=cls]", timeout=45000)
        assert page.locator("[data-platform]").count() == 6
        page.wait_for_load_state("networkidle")
        page.locator('#rail a[href="#/sources?platform=cls"]').click()
        page.wait_for_selector("[data-poll]", timeout=10000)
        assert page.locator("[data-enable]").is_enabled()
        before = page.locator("[data-enable]").get_attribute("aria-checked")
        for expected in (str(before != "true").lower(), before):
            page.locator("[data-enable]").click()
            page.locator("#dialog button[value=ok]").click()
            page.wait_for_selector(f'[data-enable][aria-checked="{expected}"]', timeout=10000)
        page.wait_for_load_state("networkidle")
        page.locator('#rail a[href="#/sources?platform=jin10"]').click()
        page.wait_for_selector('[data-enable][aria-label="金十数据平台开关"]')
        assert not errors, errors
        print(
            "PASS member cookie, PC + preview + member Last-Event-ID, six switches, PC toggle and restore"
        )


if __name__ == "__main__":
    main()
