"""Phase 024, only on the restored, isolated stack. Never writes the daily library."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from tests.check_community import BASE, CID, PORT, send, write
from tests.check_community_scope import outsider, sql
from tests.check_enterprise import Device
from tests.check_knowledge import example, login, part, require_replica, revision, uid

K = "/v1/knowledge/"
P = K + "articles/" + CID + "/"
N = BASE + "notifications"
BOT = K + "bot/"
POSTS = BASE + "posts/"
REPORTS = BASE + "reports"


def put(d, url, body=None, expected=200, headers=None):
    return d.request(url, body or {}, expected, "PUT", headers)


def delete(d, url, expected=200, headers=None):
    return d.request(url, expected=expected, method="DELETE", headers=headers)


def match(d, resource, query, field, key):
    rows = d.request(BOT + "search", dict(resource=resource, query=query))["items"]
    assert any(row.get(field) == key for row in rows), resource
    assert all(not {"citation", "body", "segments", "user_id"}.intersection(row) for row in rows)


def activity(a, b, pc, admin, other):
    tag = "复盘" + uid()[:8]
    first = send(a, dict(kind="original", body=tag + " #研究"))
    next_post = send(b, dict(kind="original", body=tag + " 第二帖"))
    key = first["id"]
    path = POSTS + key
    assert first["like_count"] == 0 and not first["saved"]
    before = a.request(N + "/unread-count")["unread"]
    put(b, path + "/like", expected=403, headers={"X-CSRF-Token": "invalid"})
    put(other, path + "/like", expected=404)
    assert put(b, path + "/save")["saved"]
    assert put(b, path + "/save")["saved"]
    assert not a.request(path)["saved"] and not admin.request(path)["saved"]
    assert a.request(N + "/unread-count")["unread"] == before
    assert put(b, path + "/like")["like_count"] == 1
    assert put(b, path + "/like")["like_count"] == 1
    assert pc.request(N + "/unread-count")["unread"] == before + 1
    assert delete(b, path + "/like")["like_count"] == 0
    assert delete(b, path + "/like")["like_count"] == 0
    assert a.request(N + "/unread-count")["unread"] == before
    put(b, path + "/like")
    for kind in ("likes", "saves"):
        assert b.request(BASE + "me/" + kind)["items"][0]["target_id"] == key
        assert key not in str(a.request(BASE + "me/" + kind))
    article = BASE + "articles/" + CID
    with ThreadPoolExecutor(2) as pool:
        hits = list(pool.map(lambda d: put(d, article + "/like"), [a, pc]))
    assert hits[0]["like_count"] == hits[1]["like_count"] == 1
    assert not b.request(article + "/reactions")["liked"]
    assert delete(pc, article + "/like")["like_count"] == 0
    c = write(b, "posts/" + key + "/comments", "回应" + tag)
    assert a.request(BASE + "search", dict(query="回应" + tag))["items"][0]["id"] == key
    cp = BASE + "comments/" + c["id"]
    assert put(a, cp + "/like")["liked"] and put(a, cp + "/save")["saved"]
    own_before = b.request(N + "/unread-count")["unread"]
    write(b, "comments/" + c["id"] + "/replies", "自我补充")
    assert b.request(N + "/unread-count")["unread"] == own_before
    reply = write(a, "comments/" + c["id"] + "/replies", "不同角度")
    seen = b.request(N + "?unread_only=true&replies_only=true")["items"]
    assert seen[0]["target_id"] == reply["id"]
    seq = seen[0]["seq"]
    put(a, N + f"/{seq}/read", expected=404)
    assert put(b, N + f"/{seq}/read")["changed"] == 1
    assert put(b, N + f"/{seq}/read")["changed"] == 0
    old = pc.request(N + "?unread_only=true")["items"]
    assert {i["kind"] for i in old if i["target_id"] in (c["id"], key)} == {"like", "comment"}
    quoted = send(b, dict(kind="quote_post", quoted_post_id=key, body="继续 " + tag))
    assert a.request(N + "/read-through", dict(ids=[r["seq"] for r in old]))["changed"] == len(old)
    assert pc.request(N + "/unread-count")["unread"] == 1
    assert a.request(N + "?unread_only=true")["items"][0]["target_id"] == quoted["id"]
    search = dict(query=tag, order="hot", limit=1)
    hot = b.request(BASE + "search", search)
    assert hot["items"][0]["id"] == key and hot["items"][0]["score"] == 3
    assert (
        b.request(BASE + "search", {**search, "cursor": hot["next_cursor"]})["items"][0]["id"]
        != key
    )
    assert not other.request(BASE + "search", search)["items"]
    assert a.request(BASE + "search", dict(query="#研究"))["items"][0]["id"] == key
    assert not a.request(BASE + "search", dict(query=tag + "%"))["items"]
    put(b, BOT + "permissions", dict(scopes=["likes", "saves", "posts", "comments"]))
    for resource in ("likes", "saves"):
        match(b, resource, tag, "target_id", key)
    match(b, "posts", tag, "id", next_post["id"])
    match(b, "comments", tag, "id", c["id"])
    assert not b.request(BOT + "search", dict(resource="posts", query=tag + " #研究"))["items"]
    print(
        "PASS deduplicated likes, private saves, live reply/comment/quote inbox, search and seven-day ranking"
    )
    report = dict(target="posts", target_id=key, reason="核查样本")
    other.request(REPORTS, report, 404)
    item = b.request(REPORTS, report, 201)
    assert b.request(REPORTS, report, 201)["id"] == item["id"]
    b.request(REPORTS, expected=403)
    assert not other.request(REPORTS)["items"]
    review = REPORTS + "/" + item["id"] + "/resolve"
    decision = dict(action="hide", reason="已核查，仅测试副本")
    b.request(review, decision, 403)
    other.request(review, decision, 404)
    admin.request(review, dict(action="hide", reason=" "), 422)
    assert admin.request(REPORTS)["items"][0]["target_id"] == key
    assert admin.request(review, decision)["status"] == "hidden"
    admin.request(review, decision, 409)
    assert admin.request(REPORTS + "?closed=true")["items"][0]["decision"] == decision["reason"]
    assert a.request(N + "/unread-count")["unread"] == 0
    assert key not in str(a.request(N)) and c["id"] not in str(b.request(N))
    assert b.request(POSTS + quoted["id"])["citation"] == {"state": "unavailable"}
    assert key not in str(b.request(BASE + "search", dict(query=tag))["items"])
    assert not a.request(BASE + "search", dict(query="回应" + tag))["items"]
    for resource in ("likes", "saves", "comments"):
        assert not b.request(BOT + "search", dict(resource=resource, query=tag))["items"]
    match(b, "posts", tag, "id", quoted["id"])
    put(b, BOT + "permissions", dict(scopes=[]))
    print("PASS personal discussion search, no nested quotes, removal after moderation")
    for d, target in ((b, key), (a, c["id"])):
        for kind in ("likes", "saves"):
            assert target not in str(d.request(BASE + "me/" + kind))
    secondary = write(a, "posts/" + next_post["id"] + "/comments", "保留评论")
    report2 = b.request(
        REPORTS, dict(target="comments", target_id=secondary["id"], reason="需确认"), 201
    )
    assert (
        admin.request(
            REPORTS + "/" + report2["id"] + "/resolve", dict(action="dismiss", reason="允许保留")
        )["status"]
        == "dismissed"
    )
    assert b.request(BASE + "comments/" + secondary["id"])["body"] == "保留评论"
    assert (
        sql(
            f"SELECT count(*) FROM community.events WHERE action='hidden' AND target_id='{UUID(key)}'"
        )
        == "1"
    )
    assert sql("SET ROLE dp_app;SELECT count(*) FROM community.notifications") == "0"
    print("PASS report dedup, outsider blocked, audited hide, dismiss and cross-entry removal")


def reading_search(a, b, pc):
    doc, x, _ = example(a, b)
    cid, v = doc["id"], doc["version"]
    base = K + "articles/" + cid + "/"
    state = a.request(base + "opens", dict(operation_id=uid(), version=v))
    bookmark = put(a, K + "bookmarks/" + cid)
    segment = part(x, 0, 12)
    line = a.request(
        base + "highlights",
        dict(version=v, segments=[segment], operation_id=uid(), color="blue"),
        201,
    )
    try:
        scopes = ["bookmarks", "highlights", "history"]
        put(a, BOT + "permissions", dict(scopes=scopes))
        for resource in ("bookmarks", "history"):
            match(pc, resource, doc["title"][:24], "content_id", cid)
        match(pc, "highlights", segment["selected_text"], "id", line["id"])
        member = UUID(a.request("/v1/auth/session")["user_id"])
        sql(
            "UPDATE knowledge.bot_access SET expires_at=now()-interval '1 second' "
            f"WHERE user_id='{member}'"
        )
        assert not pc.request(BOT + "permissions")["scopes"]
        pc.request(BOT + "search", dict(resource="history", query=doc["title"][:24]), 403)
    finally:
        put(a, BOT + "permissions", dict(scopes=[]))
        delete(a, K + "bookmarks/" + cid, 204, revision(bookmark))
        delete(a, K + "highlights/" + line["id"], 204, revision(line))
        delete(a, K + "history/" + cid + "?through=" + str(state["visit"]))
    print("PASS cross-session search of current bookmarks, highlights and history, expiry denied")


def personal(a, b, pc, admin):
    doc = a.request("/v2/contents/" + CID)
    assert doc["version"] == 1
    opened = dict(operation_id=uid(), version=1)
    other_history = b.request(K + "history")
    admin_state = admin.request(P + "progress")
    state = a.request(P + "opens", opened)
    assert a.request(P + "opens", opened)["visits"] == state["visits"]
    assert b.request(K + "history") == other_history
    assert all(v["visit"] != state["visit"] for v in other_history["items"])
    point = dict(version=1, paragraph_id="p3", fraction=2345, progress=6150)
    put(a, P + "progress", point, 428)
    put(a, P + "progress", {**point, "paragraph_id": "p999999"}, 422, revision(state))
    saved = put(a, P + "progress", point, headers=revision(state))
    assert pc.request(P + "progress")["progress"] == 6150
    assert admin.request(P + "progress") == admin_state
    put(pc, P + "progress", {**point, "progress": 21}, 412, revision(state))
    recent = pc.request(K + "history")
    assert recent["items"][0]["paragraph_id"] == "p3"
    newer = pc.request(P + "opens", dict(operation_id=uid(), version=1))
    cleared = a.request(K + "history/clear", dict(through=recent["through"]))
    assert cleared["changed"] == len(recent["items"]) - 1
    assert pc.request(K + "history")["items"][0]["visit"] == newer["visit"]
    assert delete(a, K + "history/" + CID + "?through=" + str(newer["visit"]))["changed"] == 1
    assert CID not in str(pc.request(K + "history"))
    assert pc.request(P + "progress")["progress"] == 6150
    a.request(P + "opens", opened, 409)
    put(pc, P + "progress", point, 412, revision(saved))
    delete(pc, P + "progress", 204, revision(pc.request(P + "progress")))
    assert not a.request(P + "progress")["progress"]
    print("PASS actual article p3, concurrent progress, retries and safe history clearance")
    secret = "研究底稿" + uid()
    note = a.request(
        K + "notes", dict(content_id=CID, content_version=1, body=secret, operation_id=uid()), 201
    )
    query = dict(resource="notes", query=secret)
    put(a, BOT + "permissions", dict(scopes=[]))
    a.request(BOT + "search", query, 403)
    put(a, BOT + "permissions", dict(scopes=["notes", "saves", "history"], hours=1))
    assert note["id"] in str(pc.request(BOT + "search", query))
    assert secret not in str(pc.request(BOT + "search", dict(resource="saves", query=secret)))
    a.request(BOT + "search", dict(resource="bookmarks", query=secret), 403)
    for d in (admin, b):
        put(d, BOT + "permissions", dict(scopes=["notes"]))
        assert not d.request(BOT + "search", query)["items"]
        d.request(BOT + "search", {**query, "user_id": uid()}, 422)
        put(d, BOT + "permissions", dict(scopes=[]))
    put(pc, BOT + "permissions", dict(scopes=[]))
    a.request(BOT + "search", query, 403)
    delete(a, K + "notes/" + note["id"], 204, revision(note))
    assert int(sql("SELECT count(*) FROM knowledge.bot_audit WHERE action='deny'")) >= 3
    assert sql("SET ROLE kn_app;SELECT count(*) FROM knowledge.reading") == "0"
    print("PASS opt-in scoped search, own note only, no caller-supplied user, revocation and audit")


def main():
    require_replica()
    Device(PORT).request(N, expected=401)
    users = []
    try:
        for name in ["reader.chen", "reader.lin", "reader.chen", "demo.admin"]:
            users.append(login(PORT, name))
        users.append(outsider())
        activity(*users)
        personal(*users[:4])
        reading_search(*users[:3])
    finally:
        for d in users:
            d.request("/v1/auth/logout", {})


if __name__ == "__main__":
    main()
