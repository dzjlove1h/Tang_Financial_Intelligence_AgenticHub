"""Read-only live API acceptance. No raw text, credentials or connection strings in the report."""

import argparse
import json
import math
import os
import time
from datetime import UTC, datetime
from http.client import IncompleteRead
from statistics import mean
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def main() -> None:
    """Observe real subscribed messages and compare replay IDs. Fail on any divergence."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument(
        "--local", action="store_true", help="Use the configured loopback-only development identity"
    )
    args = parser.parse_args()
    base = os.environ["TEST_BASE_URL"] + "/v1/flash-news"
    if args.local and urlsplit(base).hostname not in ("127.0.0.1", "localhost", "::1"):
        parser.error("--local requires the loopback API")
    headers = {} if args.local else {"Authorization": "Bearer " + os.environ["FLASH_TEST_TOKEN"]}

    def request(path):
        return urlopen(Request(base + path, headers=headers), timeout=25)

    def get(path):
        with request(path) as reply:
            return json.load(reply)

    page = get("?limit=200")
    cursor = page["event_cursor"]
    print(
        json.dumps(
            {
                "start": datetime.now(UTC).isoformat(),
                "initial": len(page["items"]),
                "cursor": cursor,
            }
        ),
        flush=True,
    )
    seen = {}
    end = time.monotonic() + args.seconds
    reconnects = 0
    while time.monotonic() < end:
        try:
            with request("/stream?after=" + str(max(seen, default=cursor))) as response:
                assert response.headers.get_content_type() == "text/event-stream"
                for line in response:
                    if time.monotonic() >= end:
                        break
                    if not line.startswith(b"data: "):
                        continue
                    received = datetime.now(UTC)
                    event = json.loads(line[6:])
                    event_id = event["event_id"]
                    assert event_id > max(seen, default=cursor)
                    item = event["item"]
                    ms = (
                        received - datetime.fromisoformat(item["first_received_at"])
                    ).total_seconds() * 1000
                    seen[event_id] = (event["platform"], ms, event["type"])
                    print(
                        json.dumps(
                            {
                                "event": event_id,
                                "platform": event["platform"],
                                "type": event["type"],
                                "t0": item["official_published_at"],
                                "display": item["published_at"],
                                "t1": item["first_received_at"],
                                "client": received.isoformat(),
                                "client_ms": round(ms, 2) if event["type"] == "created" else None,
                            }
                        ),
                        flush=True,
                    )
        except (OSError, EOFError, IncompleteRead):
            reconnects += 1
            if reconnects > 10:
                raise
            time.sleep(3)
    replay = []
    after = cursor
    while True:
        page = get(f"/changes?after={after}&limit=200")
        replay.extend(event["event_id"] for event in page["items"])
        if not page["has_more"]:
            break
        after = page["cursor"]
    covered = [i for i in replay if i <= max(seen, default=cursor)]
    assert covered == list(seen), "SSE and durable replay diverged"
    for channel in ("cls", "jin10"):
        delays = sorted(
            ms for platform, ms, kind in seen.values() if platform == channel and kind == "created"
        )
        latest = get("?platform=" + channel + "&limit=1")["items"]
        assert latest and get("/" + latest[0]["id"])["id"] == latest[0]["id"]
        assert get("/" + latest[0]["id"] + "/versions")["items"]
        print(
            json.dumps(
                {
                    "channel": channel,
                    "new": len(delays),
                    "mean_ms": round(mean(delays), 2) if delays else None,
                    "p95_ms": round(delays[math.ceil(len(delays) * 0.95) - 1], 2)
                    if delays
                    else None,
                    "max_ms": round(max(delays), 2) if delays else None,
                }
            )
        )
    print(
        json.dumps(
            {
                "end": datetime.now(UTC).isoformat(),
                "verified": len(covered),
                "reconnects": reconnects,
                "pending_at_close": len(replay) - len(covered),
            }
        )
    )


if __name__ == "__main__":
    main()
