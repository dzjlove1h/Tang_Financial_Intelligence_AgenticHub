"""End-to-end member checks. Source changes are allowed only on the disposable local replica."""

import argparse
import json
import subprocess
from http.client import HTTPConnection
from pathlib import Path
from uuid import uuid4

from tests.check_enterprise import Device

K = "/v1/knowledge"
CREDS = Path(".local/012-accounts/模拟账号.txt")


def uid() -> str:
    return str(uuid4())


def login(port, name):
    rows = CREDS.read_text(encoding="utf-8-sig").splitlines()
    secrets = {line.split("\t")[0]: line.split("\t")[-1] for line in rows[2:]}
    d = Device(port)
    d.login(rows[0].split()[-1], name, secrets[name], "021 · API " + uid()[:6])
    return d


def part(p, a, b):
    return dict(paragraph_id=p["id"], start=a, end=b, selected_text=p["text"][a:b])


def state(device, cid, version):
    return device.request(f"{K}/articles/{cid}/state?version={version}")


def revision(obj):
    return {"If-Match": f'"{obj["revision"]}"'}


def example(a, b):
    for row in a.request("/v1/contents?limit=100")["items"]:
        if (row.get("body_chars") or 0) < 500:
            continue
        cid = row["id"]
        article = a.request("/v2/contents/" + cid)
        ps = [
            p for p in article["content_blocks"] if p["type"] == "paragraph" and p["text"].strip()
        ]
        for x, y in zip(ps, ps[1:]):
            if (
                min(len(x["text"]), len(y["text"])) < 14
                or max(len(x["text"]), len(y["text"])) > 3000
            ):
                continue
            snapshots = [state(d, cid, article["version"]) for d in (a, b)]
            if any(s[k] for s in snapshots for k in ("bookmark", "highlights", "notes")):
                break
            return article, x, y
    raise AssertionError("No suitable shared article")


def cross_device(a, b, pc, admin, doc, x, y):
    cid, v = doc["id"], doc["version"]
    create = f"{K}/articles/{cid}/highlights"
    path = K + "/highlights/"
    bookmark = K + "/bookmarks/" + cid
    request = dict(
        version=v,
        segments=[part(x, len(x["text"]) - 10, len(x["text"])), part(y, 0, 9)],
        note="仅本人可见 " + uid(),
        operation_id=uid(),
        color="blue",
    )
    overlap = dict(version=v, segments=[part(y, 2, 12)], operation_id=uid(), color="pink")
    a.request(create, {**request, "segments": list(reversed(request["segments"]))}, 422)
    a.request(create, {**request, "note": " "}, 422)
    a.request(create, request, 403, headers={"X-CSRF-Token": "invalid"})
    h = a.request(create, request, 201)
    assert pc.request(create, request, 201)["id"] == h["id"]
    a.request(create, {**request, "color": "pink"}, 409)
    h2 = a.request(create, overlap, 201)
    hp = path + h["id"]
    s = state(pc, cid, v)
    hits = {i["id"]: i for i in s["highlights"]}
    assert len(hits[h["id"]]["ranges"]) == 2
    assert hits[h["id"]]["ranges"][1]["end"] > hits[h2["id"]]["ranges"][0]["start"]
    n = next(n for n in s["notes"] if n["highlight_id"] == h["id"])
    assert n["body"] == request["note"]
    pc.request(hp, {"color": "green"}, 428, "PATCH")
    query = K + "/highlights?content_id=" + cid
    assert pc.request(query + "&color=blue")["items"][0]["id"] == h["id"]
    page = pc.request(query + "&limit=1")
    tail = pc.request(query + "&limit=1&cursor=" + page["next_cursor"])
    assert {page["items"][0]["id"], tail["items"][0]["id"]} == {h["id"], h2["id"]}
    assert tail["next_cursor"] is None
    note = K + "/notes/" + n["id"]
    folder = a.request(K + "/folders", dict(name="宏观 " + uid(), operation_id=uid()), 201)
    fp = K + "/folders/" + folder["id"]
    folder = pc.request(
        fp, dict(name="研究 " + uid(), sort_order=1), method="PATCH", headers=revision(folder)
    )
    mark = pc.request(bookmark, dict(folder_id=folder["id"]), method="PUT")
    assert a.request(bookmark, dict(folder_id=folder["id"]), method="PUT") == mark
    moved = a.request(bookmark, {}, method="PUT", headers=revision(mark))
    assert moved["folder_id"] is None
    mark = pc.request(bookmark, dict(folder_id=folder["id"]), method="PUT", headers=revision(moved))
    for other in (b, admin):
        other.request(hp, expected=404)
        other.request(hp + "/anchors", expected=404)
        other.request(hp, {"color": "green"}, 404, "PATCH", revision(h))
        other.request(note, expected=404)
        other.request(note, expected=404, method="DELETE", headers=revision(n))
        other.request(fp, expected=404, method="DELETE", headers=revision(folder))
        other.request(bookmark, dict(folder_id=folder["id"]), 404, "PUT")
        other.request(
            K + "/notes",
            dict(
                content_id=cid,
                content_version=v,
                highlight_id=h["id"],
                body="拒绝跨用户挂接",
                operation_id=uid(),
            ),
            404,
        )
        assert request["note"] not in json.dumps(state(other, cid, v), ensure_ascii=False)
        assert h["id"] not in json.dumps(other.request(K + "/highlights?content_id=" + cid))
        assert folder["id"] not in json.dumps(other.request(K + "/folders"))
    mark_b = b.request(bookmark, {}, method="PUT")
    b_h = b.request(create, overlap, 201)
    assert b_h["id"] != h2["id"]
    assert state(a, cid, v)["bookmark"]["folder_id"] == folder["id"]
    a.request(fp, expected=204, method="DELETE", headers=revision(folder))
    fresh = state(pc, cid, v)["bookmark"]
    assert fresh and not fresh["folder_id"]
    pc.request(bookmark, expected=412, method="DELETE", headers=revision(mark))
    pc.request(bookmark, expected=204, method="DELETE", headers=revision(fresh))
    other_saved = state(b, cid, v)["bookmark"]
    assert all(other_saved[k] == mark_b[k] for k in ("content_id", "folder_id", "revision"))
    b.request(bookmark, expected=204, method="DELETE", headers=revision(mark_b))
    b.request(path + b_h["id"], expected=204, method="DELETE", headers=revision(b_h))
    updated = pc.request(
        note, dict(body="来自另一设备 " + uid()), method="PATCH", headers=revision(n)
    )
    a.request(note, dict(body="stale"), 412, "PATCH", revision(n))
    color = pc.request(hp, dict(color="green"), method="PATCH", headers=revision(h))
    a.request(hp, expected=412, method="DELETE", headers=revision(h))
    pc.request(hp, expected=204, method="DELETE", headers=revision(color))
    detached = a.request(note)
    assert detached["highlight_id"] is None and detached["body"] == updated["body"]
    a.request(note, expected=204, method="DELETE", headers=revision(detached))
    assert a.request(path + h2["id"])["status"] == "resolved"
    a.request(path + h2["id"], expected=204, method="DELETE", headers=revision(h2))
    assert h["id"] not in json.dumps(state(pc, cid, v))
    print(
        "PASS same article",
        cid,
        "v",
        v,
        x["id"],
        y["id"],
        "two readers, admin and phone/PC, overlap, cross-paragraph, CAS, retry, folders, detach",
    )


def require_replica() -> None:
    """Refuse version writes unless both local ports belong to the disposable stack."""
    project = "tang-acceptance-knowledge0211214"
    ports = subprocess.check_output(
        [
            "docker",
            "ps",
            "--filter",
            "label=com.docker.compose.project=" + project,
            "--format",
            "{{.Names}} {{.Ports}}",
        ],
        text=True,
    ).splitlines()
    for service, port in (("api", 65121), ("knowledge", 65122)):
        if f"{project}-{service}-1 127.0.0.1:{port}->8000/tcp" not in ports:
            raise RuntimeError("Expected the disposable 021 stack on both replica ports")


def ingest(admin, path, doc, method="POST"):
    """Only submit staged versions to the explicitly isolated API port."""
    assert admin.port == 65123
    c = HTTPConnection("127.0.0.1", 65121, timeout=30)
    c.request(
        method,
        "/v1/" + path,
        json.dumps(doc),
        {**admin.headers, "Origin": "http://127.0.0.1:65121"},
    )
    reply = c.getresponse()
    raw = reply.read()
    c.close()
    assert reply.status == 200, (path, reply.status, reply.getheader("X-Request-ID"))
    return json.loads(raw)


def versions(admin, a, pc, x, y):
    assert a.port == admin.port == pc.port == 65123
    label = "k21" + uid().replace("-", "")[:11]
    sid = ingest(
        admin, "sources", dict(platform="x", handle=label, display_name=label, scope="organization")
    )["id"]
    marker = "📊👩🏽‍💻e\u0301"
    lines = [x["text"].strip(), y["text"].strip(), marker + " 版本核对"]

    def stage(body):
        doc = dict(
            source_ref=sid,
            platform="x",
            external_content_id=label,
            retention_basis="隔离数据库·同企业原文恢复测试",
            title=label,
            body_text=body,
        )
        ingest(admin, f"sources/{sid}/inputs", dict(operation_id=uid(), document=doc))
        ingest(admin, f"sources/{sid}/sync", dict(operation_id=uid()))

    text = "\n".join(lines)
    stage(text)
    cid = a.request("/v1/contents?query=" + label)["items"][0]["id"]
    create = f"{K}/articles/{cid}/highlights"
    seg = [
        part(dict(id="p1", text=lines[0]), len(lines[0]) - 9, len(lines[0])),
        part(dict(id="p2", text=lines[1]), 0, 11),
    ]
    h = a.request(create, dict(version=1, segments=seg, operation_id=uid(), note=label), 201)
    p = K + "/highlights/" + h["id"]
    emoji = part(dict(id="p3", text=lines[2]), 0, len(marker))
    a.request(
        create,
        dict(
            version=1,
            segments=[{**emoji, "end": 2, "selected_text": marker[:2]}],
            operation_id=uid(),
        ),
        422,
    )
    single = a.request(create, dict(version=1, segments=[emoji], operation_id=uid()), 201)
    stage("新增导语\n" + text)
    one = pc.request(
        f"/v1/contents/{cid}/anchors/resolve",
        dict(
            original_version=1, paragraph_id="p3", start=0, selected_text=marker, target_version=2
        ),
    )
    assert one["paragraph_id"] == "p4" and one["end"] == len(marker)
    group = pc.request(
        f"/v2/contents/{cid}/anchors/resolve-batch",
        dict(
            target_version=2,
            selections=[
                dict(original_version=1, segments=seg),
                dict(original_version=1, segments=[emoji]),
            ],
        ),
    )
    assert [r["ranges"][0]["paragraph_id"] for r in group["items"]] == ["p2", "p4"]
    assert pc.request(p)["ranges"][0]["paragraph_id"] == "p2"
    stage(text + "\n" + text)
    assert pc.request(p)["status"] == "ambiguous" and not pc.request(p)["ranges"]
    stage("修订后仅保留这段说明。\n" + lines[1])
    assert pc.request(p)["status"] == "missing"
    pick = part(dict(id="p1", text="修订后仅保留这段说明。"), 0, 6)
    patch = dict(version=4, segments=[pick], operation_id=uid(), reason="relink")
    revised = pc.request(p + "/anchors", patch, headers=revision(h))
    a.request(p + "/anchors", {**patch, "operation_id": uid()}, 412, headers=revision(h))
    assert revised["original_version"] == 1 and revised["anchor_no"] == 2
    assert [r["version"] for r in a.request(p + "/anchors")["items"]] == [4, 1]
    restored = a.request(p)
    assert (
        restored["status"] == "resolved"
        and restored["quote"] == pick["selected_text"]
        and restored["notes"][0]["body"] == label
    )
    assert a.request(K + "/highlights/" + single["id"])["status"] == "missing"
    print(
        "PASS isolated four real API versions",
        cid,
        "V1 + batch, unicode, move, duplicate, missing, relink, history and note preserved",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--replica", action="store_true")
    args = parser.parse_args()
    if args.replica:
        require_replica()
    port = 65123 if args.replica else 4180
    devices = []
    try:
        Device(port).request(K + "/folders", expected=401)
        for name in ["reader.chen", "reader.lin", "reader.chen", "demo.admin"]:
            devices.append(login(port, name))
        a, b, pc, admin = devices
        doc, x, y = example(a, b)
        cross_device(a, b, pc, admin, doc, x, y)
        if args.replica:
            versions(admin, a, pc, x, y)
    finally:
        for d in devices:
            d.request("/v1/auth/logout", {})


if __name__ == "__main__":
    main()
