"""024. Exercise group boundaries only on the verified disposable real stack."""

from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

from tests.check_activity import BOT, POSTS, REPORTS, N, delete, match, put
from tests.check_community import (
    BASE,
    CID,
    PORT,
    confirm,
    fixture,
    policy,
    ref_article,
    send,
    snapshot,
    write,
)
from tests.check_community_scope import outsider, sql
from tests.check_enterprise import Device
from tests.check_knowledge import login, require_replica, revision, uid

G = BASE + "groups"
C = BASE + "comments/"
ARTICLE = BASE + "articles/" + CID + "/"
PIC = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


def group_packet(title, members):
    return dict(operation_id=uid(), name=title, members=members)


def within(group, **fields):
    return dict(audience="group", group_id=group["id"], **fields)


def update(admin, group, ids, expected=200, name=None):
    return put(
        admin,
        G + "/" + group["id"],
        dict(name=name or group["name"], members=ids),
        expected,
        revision(group),
    )


def blocked(d, ident, tag, comment, selection, gid):
    base = POSTS + ident
    for path in (
        base,
        base + "/comments",
        base + "/image",
        C + comment,
        C + comment + "/replies",
        C + selection,
    ):
        d.request(path, expected=404)
    for ending in ("like", "save"):
        put(d, base + "/" + ending, expected=404)
    d.request(base + "/comments", dict(body=tag, operation_id=uid()), 404)
    d.request(C + comment + "/replies", dict(body=tag, operation_id=uid()), 404)
    d.request(REPORTS, dict(target="posts", target_id=ident, reason=tag), 404)
    snapshot(d, dict(kind="quote_post", quoted_post_id=ident, body=tag), 404)
    snapshot(d, dict(audience="group", group_id=gid, kind="original", body=tag), 404)
    d.request(BASE + "search", dict(group_id=gid, query=tag), 404)
    for sort in ("recent", "hot"):
        r = d.request(BASE + "search", dict(order=sort, query=tag, limit=1))
        assert not r["items"] and not r["next_cursor"]
    for path in (
        "posts",
        "posts?mine=true",
        "comments",
        "me/likes",
        "me/saves",
        "notifications",
        "articles/" + CID + "/related-posts",
        "articles/" + CID + "/comments",
    ):
        listing = str(d.request(BASE + path))
        assert all(x not in listing for x in (tag, ident, comment, selection)), path


def exercise(a, b, desktop, admin, other):
    one, two, manager, outsider_id = [
        d.request("/v1/auth/session")["user_id"] for d in (a, b, admin, other)
    ]
    tag = "分组" + uid()[:10]
    body = group_packet("策略研究 " + tag, [one, two])
    Device(PORT).request(G, expected=401)
    a.request(G, body, 403)
    a.request(G + "?manage=true", expected=403)
    admin.request(G, body, 403, headers={"X-CSRF-Token": "wrong"})
    admin.request(G, group_packet(tag, [one, one]), 422)
    admin.request(G, group_packet(tag, [one, outsider_id]), 422)
    inactive = next(
        i for i in admin.request("/v1/admin/members")["items"] if i["status"] == "disabled"
    )
    admin.request(G, group_packet(tag, [inactive["user_id"]]), 422)
    first = admin.request(G, body, 201)
    gid = first["id"]
    path = G + "/" + gid
    assert admin.request(G, body, 201)["id"] == gid
    admin.request(G, {**body, "name": "改名"}, 409)
    admin.request(G, group_packet(body["name"], []), 409)
    a.request(path, expected=403)
    other.request(path, expected=404)
    assert set(admin.request(path)["members"]) == {one, two}
    assert gid not in str(admin.request(G)) and gid not in str(other.request(G + "?manage=true"))
    assert gid in str(a.request(G)) and gid in str(b.request(G))
    put(admin, path, dict(name="拒绝", members=[]), 428)
    update(admin, first, [one, outsider_id], 422)
    update(a, first, [one], 403)
    update(other, first, [outsider_id], 404)
    alt = admin.request(G, group_packet("宏观 " + tag, [one]), 201)
    packet = within(first, kind="original", body=tag + " 图文", image=PIC)
    old = confirm(a, packet)
    current = update(admin, first, [one, two], name=tag + " 研究组")
    update(admin, first, [one], 412)
    a.request(BASE + "posts", old, 409)
    snapshot(a, dict(kind="original", body=tag, group_id=gid), 422)
    snapshot(a, dict(kind="original", body=tag, audience="group"), 422)
    print(
        "PASS real members, disabled/cross-org rejected, idempotency, metadata-only admin, stale revision and preview"
    )
    sid, segments = fixture(a, b, admin)
    policy(admin, sid, True, 300)
    group_post = send(a, packet)
    pid = group_post["id"]
    assert b.request(POSTS + pid + "/image").startswith(b"\xff\xd8")
    assert group_post["group_id"] == gid
    article = send(a, within(current, **{**ref_article(CID, sid), "body": tag + " 原文"}))
    assert article["id"] in str(b.request(ARTICLE + "related-posts"))
    assert article["id"] not in str(admin.request(ARTICLE + "related-posts"))
    selection = within(
        current,
        kind="selection_comment",
        content_id=CID,
        source_id=sid,
        version=1,
        segments=segments,
        body=tag + " 跨段评论",
    )
    comment = a.request(ARTICLE + "comments", confirm(a, selection), 201)
    assert comment["citation"]["quoted_text"] and comment["group_id"] == gid
    assert write(b, "comments/" + comment["id"] + "/replies", tag + " 跟帖")["group_id"] == gid
    direct = within(current, kind="text", content_id=CID, version=1, body=tag + " 组内评")
    assert a.request(ARTICLE + "comments", confirm(a, direct), 201)["group_id"] == gid
    mark = a.request(
        "/v1/knowledge/articles/" + CID + "/highlights",
        dict(operation_id=uid(), version=1, segments=segments, color="blue", note="仅本人 " + tag),
        201,
    )
    shared = send(
        a,
        within(
            current,
            kind="quote_highlight",
            content_id=CID,
            version=1,
            source_id=sid,
            highlight_id=mark["id"],
            highlight_revision=mark["revision"],
            body=tag + " 仅分享选文",
        ),
    )
    assert "仅本人" not in str(b.request(POSTS + shared["id"]))
    delete(a, "/v1/knowledge/highlights/" + mark["id"], 204, revision(mark))
    assert b.request(POSTS + shared["id"])["citation"]["state"] == "available"
    ref = dict(kind="quote_post", quoted_post_id=pid, body=tag + " 同组引用")
    snapshot(a, ref, 403)
    snapshot(a, within(alt, **ref), 403)
    quoted = send(b, within(current, **ref))
    assert quoted["citation"]["post_id"] == pid
    child = write(b, "posts/" + pid + "/comments", "仅在帖内检索 " + tag)
    reply = write(a, "comments/" + child["id"] + "/replies", tag + " 回复成员")
    assert reply["group_id"] == child["group_id"] == gid
    b.request(
        POSTS + pid + "/comments", dict(operation_id=uid(), body=tag, group_id=alt["id"]), 422
    )
    report = b.request(REPORTS, dict(target="posts", target_id=pid, reason="核查 " + tag), 201)
    assert tag not in str(admin.request(REPORTS))
    admin.request(REPORTS + "/" + report["id"] + "/resolve", dict(action="hide", reason=tag), 404)
    for ending in ("like", "save"):
        put(b, POSTS + pid + "/" + ending)
    search = BASE + "search"
    hot = b.request(search, dict(query=tag, order="hot", group_id=gid, limit=1))
    assert hot["items"][0]["id"] == pid and hot["next_cursor"]
    assert not b.request(search, dict(query=tag, organization_only=True))["items"]
    assert not a.request(search, dict(query=tag, group_id=alt["id"]))["items"]
    assert b.request(search, dict(query="仅在帖内检索 " + tag))["items"][0]["id"] == pid
    assert not admin.request(search, dict(query="仅在帖内检索 " + tag))["items"]
    blocked(admin, pid, tag, child["id"], comment["id"], gid)
    print(
        "PASS real group article, selection, highlight, image, inherited replies, search, citations, no audience expansion"
    )
    pending = confirm(b, within(current, kind="original", body=tag + " 未确认"))
    msg = next(m for m in b.request(N)["items"] if m["target_id"] == reply["id"])
    assert msg["seq"] and msg["kind"] == "reply"
    unread = b.request(N + "/unread-count")["unread"]
    put(b, BOT + "permissions", dict(scopes=["saves", "likes", "posts", "comments"]))
    for key in ("likes", "saves"):
        match(desktop, key, tag, "target_id", pid)
    match(b, "posts", tag, "id", quoted["id"])
    match(b, "comments", tag, "id", child["id"])
    current = update(admin, current, [one])
    assert gid not in str(desktop.request(G))
    desktop.request(BASE + "posts", pending, 404)
    desktop.request(BASE + "posts", confirm(a, packet), 404)
    put(desktop, N + "/" + str(msg["seq"]) + "/read", expected=404)
    assert desktop.request(N + "/unread-count")["unread"] < unread
    blocked(b, pid, tag, child["id"], comment["id"], gid)
    desktop.request(POSTS + quoted["id"], expected=404)
    desktop.request(POSTS + article["id"], expected=404)
    desktop.request(POSTS + shared["id"], expected=404)
    assert tag not in str(desktop.request(search, dict(query=tag, cursor=hot["next_cursor"])))
    for key in ("likes", "saves", "posts", "comments"):
        assert not desktop.request(BOT + "search", dict(resource=key, query=tag))["items"]
    put(b, BOT + "permissions", dict(scopes=[]))
    assert b.request("/v2/contents/" + CID)["version"] == 1
    assert a.request(POSTS + quoted["id"])["body"] == ref["body"]
    policy(admin, sid, False, 0)
    assert a.request(POSTS + article["id"])["citation"]["state"] == "unavailable"
    assert a.request(POSTS + shared["id"])["citation"]["state"] == "unavailable"
    assert a.request(C + comment["id"])["citation"]["state"] == "unavailable"
    assert article["id"] not in str(a.request(ARTICLE + "related-posts"))
    print(
        "PASS immediate removal on two sessions, image, stale preview, unread, collections, Bot and independent source revocation"
    )
    current = update(admin, current, [one, two, manager])
    assert b.request(POSTS + pid)["body"] == packet["body"]
    assert tag in str(admin.request(REPORTS))
    assert (
        admin.request(REPORTS + "/" + report["id"] + "/resolve", dict(action="hide", reason=tag))[
            "status"
        ]
        == "hidden"
    )
    assert b.request(POSTS + quoted["id"])["citation"] == {"state": "unavailable"}
    delete(b, path + "/membership", 204, revision(current))
    assert gid not in str(desktop.request(G))
    b.request(POSTS + quoted["id"], expected=404)
    current = admin.request(path)
    assert two not in current["members"] and current["events"][0]["action"] == "left"

    def race(new):
        try:
            return update(admin, current, [one, manager], name=new)["revision"]
        except AssertionError as exc:
            if exc.args[0][:3] != (path, 200, 412):
                raise
            return None

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(race, [tag + " A", tag + " B"])).count(None) == 1
    newest = admin.request(path)
    assert newest["revision"] == current["revision"] + 1
    a.request(path + "/archive", {}, 403, headers=revision(newest))
    admin.request(path + "/archive", {}, 204, headers=revision(newest))
    a.request(POSTS + article["id"], expected=404)
    assert tag not in str(admin.request(REPORTS + "?closed=true"))
    assert not admin.request(path)["members"] and admin.request(path)["archived_at"]
    assert gid not in str(a.request(G))
    admin.request(G + "/" + alt["id"] + "/archive", {}, 204, headers=revision(alt))
    user = UUID(one)
    org = UUID(a.request("/v1/auth/session")["org_id"])
    assert (
        sql(f"""SET ROLE dp_app; SET community.org='{org}';SET community.member='{user}';
        SELECT count(*) FROM community.posts WHERE group_id='{UUID(gid)}'""")
        == "0"
    )
    print(
        "PASS explicit readmission, member admin moderation, leave, concurrent changes, irreversible archive and RLS"
    )


def main():
    require_replica()
    users = []
    try:
        for name in ("reader.chen", "reader.lin", "reader.lin", "demo.admin"):
            users.append(login(PORT, name))
        users.append(outsider())
        exercise(*users)
    finally:
        for d in users:
            d.request("/v1/auth/logout", {})


if __name__ == "__main__":
    main()
