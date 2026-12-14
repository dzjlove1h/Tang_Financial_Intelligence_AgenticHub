"""Exercise publications exclusively on the verified 021/023 local clone."""

import base64
import json
from concurrent.futures import ThreadPoolExecutor

from tests.check_enterprise import Device
from tests.check_knowledge import ingest, login, part, require_replica, revision, uid

PORT = 65123
BASE = "/v1/community/"
CID = "048903a7-c71a-4eac-a833-08233cc1ea95"


def policy(admin, sid, article, cap, expected=200):
    admin.request(
        f"/v1/sources/{sid}/quote-permission",
        dict(allow_article=article, max_excerpt=cap, basis="隔离复本内验证成员引用范围"),
        expected,
        "PUT",
    )


def snapshot(d, body, status=200):
    return d.request(BASE + "publication-previews", body, status)


def confirm(d, body):
    return dict(**body, operation_id=uid(), preview_token=snapshot(d, body)["preview_token"])


def send(d, body):
    return d.request(BASE + "posts", confirm(d, body), 201)


def write(d, path, body):
    return d.request(BASE + path, dict(body=body, operation_id=uid()), 201)


def ref_article(cid, sid, v=1):
    return dict(
        kind="quote_article", content_id=cid, source_id=sid, version=v, body="核对这篇文章的假设"
    )


def fixture(a, b, admin):
    doc = a.request("/v2/contents/" + CID)
    assert doc["version"] == 1 and b.request("/v2/contents/" + CID)["version"] == 1
    parts = [p for p in doc["content_blocks"] if p["type"] == "paragraph" and p["text"].strip()]
    x, y = parts[:2]
    seg = [part(x, len(x["text"]) - 9, len(x["text"])), part(y, 0, 9)]
    sid = a.request(BASE + f"articles/{CID}/permissions")["items"][0]["source_id"]
    policy(admin, sid, False, 0)
    policy(b, sid, True, 100, 403)
    snapshot(a, ref_article(CID, sid), 403)
    return sid, seg


def main():
    require_replica()
    Device(PORT).request(BASE + "posts", expected=401)
    devices = []
    try:
        for name in ["reader.chen", "reader.lin", "reader.chen", "demo.admin"]:
            devices.append(login(PORT, name))
        a, b, pc, admin = devices
        sid, segments = fixture(a, b, admin)
        article = BASE + f"articles/{CID}/comments"
        posts = BASE + "posts"
        comments = BASE + "comments/"
        plain = dict(body="请留意口径", operation_id=uid(), kind="text", content_id=CID, version=1)
        a.request(article, plain, 403, headers={"X-CSRF-Token": "wrong"})
        direct = a.request(article, plain, 201)
        assert not direct["citation"]
        reply = write(b, "comments/" + direct["id"] + "/replies", "建议逐项拆分")
        assert reply["thread_id"] == direct["thread_id"] and reply["content_version"] == 1
        secret = "不应公开 " + uid()
        mark = a.request(
            f"/v1/knowledge/articles/{CID}/highlights",
            dict(operation_id=uid(), version=1, segments=segments, color="pink", note=secret),
            201,
        )
        share = dict(
            kind="quote_highlight",
            source_id=sid,
            content_id=CID,
            version=1,
            highlight_id=mark["id"],
            highlight_revision=mark["revision"],
            body="这段值得结合上下文再读",
        )
        quote = "\n".join(s["selected_text"] for s in segments)
        snapshot(a, share, 403)
        policy(admin, sid, False, len(quote) - 1)
        snapshot(a, share, 403)
        policy(admin, sid, False, len(quote))
        snapshot(a, ref_article(CID, sid), 403)
        snapshot(b, share, 404)
        snapshot(admin, share, 404)
        snapshot(a, {**share, "note": secret}, 422)
        pre = len(a.request(posts)["items"])
        preview = snapshot(a, share)
        assert preview["citation"]["quoted_text"] == quote and len(a.request(posts)["items"]) == pre
        check = {**share, "operation_id": uid(), "preview_token": preview["preview_token"]}
        a.request(posts, {**check, "body": "改过的公开正文"}, 409)
        pc.request(posts, check, 409)
        a.request(posts, {**share, "operation_id": uid()}, 428)
        # A new permission decision invalidates the old preview even if the excerpt still fits.
        policy(admin, sid, False, len(quote) + 1)
        a.request(posts, check, 409)
        prior_revision = confirm(a, share)
        mark = pc.request(
            "/v1/knowledge/highlights/" + mark["id"],
            {"color": "green"},
            method="PATCH",
            headers=revision(mark),
        )
        a.request(posts, prior_revision, 412)
        assert len(a.request(posts)["items"]) == pre
        share["highlight_revision"] = mark["revision"]
        packet = confirm(a, share)
        with ThreadPoolExecutor(2) as pool:
            left, right = list(pool.map(lambda _: a.request(posts, packet, 201), range(2)))
        assert left["id"] == right["id"] and len(a.request(posts)["items"]) == pre + 1
        pc.request(posts, {**packet, "body": "变更操作"}, 409)
        path = posts + "/" + left["id"]
        assert a.request(path)["mine"] and not b.request(path)["mine"]
        for obj in [preview, left, b.request(path), admin.request(posts)]:
            out = json.dumps(obj, ensure_ascii=False)
            assert all(
                k not in out
                for k in (
                    secret,
                    mark["id"],
                    "highlight_id",
                    "prefix",
                    "suffix",
                    '"color"',
                    '"note"',
                )
            )
        a.request(
            "/v1/knowledge/highlights/" + mark["id"] + "?notes=delete",
            expected=204,
            method="DELETE",
            headers=revision(mark),
        )
        assert b.request(path)["citation"]["quoted_text"] == quote
        print(
            "PASS private isolation, fresh public text, cancellation, whole selection cap, session binding, concurrent confirmation and private deletion"
        )
        selection = dict(
            kind="selection_comment",
            source_id=sid,
            content_id=CID,
            version=1,
            segments=segments,
            body="选句评论",
        )
        review = b.request(article, confirm(b, selection), 201)
        assert (
            review["thread_id"] == direct["thread_id"]
            and review["citation"]["quoted_text"] == quote
        )
        policy(admin, sid, True, 0)
        assert b.request(path)["citation"] == {"state": "unavailable"}
        assert b.request(comments + review["id"])["citation"] == {"state": "unavailable"}
        assert not b.request(BASE + f"articles/{CID}/related-posts")["items"]
        snapshot(b, selection, 403)
        policy(admin, sid, True, 300)
        assert a.request(path)["citation"] == {"state": "unavailable"}
        f1, f2 = [send(a, ref_article(CID, sid)) for _ in range(2)]
        assert len({direct["thread_id"], f1["thread_id"], f2["thread_id"], left["thread_id"]}) == 4
        p1, p2 = [posts + "/" + f["id"] for f in (f1, f2)]
        under1 = write(b, "posts/" + f1["id"] + "/comments", "第一条转发")
        under2 = write(a, "posts/" + f2["id"] + "/comments", "第二条转发")
        m = write(a, "comments/" + under1["id"] + "/replies", "第一帖的回复")
        b.request(p2 + "/comments", dict(operation_id=uid(), parent_id=m["id"], body="跨帖"), 422)
        assert m["thread_id"] == f1["thread_id"]
        assert [r["id"] for r in b.request(p2 + "/comments")["items"]] == [under2["id"]]
        assert under1["id"] not in json.dumps(a.request(article))
        assert len(a.request(p1 + "/comments")["items"]) == 2
        assert b.request(comments + under1["id"] + "/replies")["items"][0]["id"] == m["id"]
        a.request(comments + direct["id"], expected=204, method="DELETE")
        assert "body" not in b.request(comments + direct["id"])
        assert b.request(comments + reply["id"])["body"] == reply["body"]
        b.request(
            comments + direct["id"] + "/replies", dict(operation_id=uid(), body="已删除"), 409
        )
        quote_post = dict(kind="quote_post", quoted_post_id=f1["id"], body="我的另一种解释")
        quoted = send(b, quote_post)
        qpath = posts + "/" + quoted["id"]
        assert quoted["citation"]["body"] == f1["body"] and "source_url" not in quoted["citation"]
        b.request(p1 + "/withdraw", {}, 404)
        b.request(p1 + "/citation", expected=404, method="DELETE")
        b.request(p1 + "/hide", {}, 403)
        a.request(p1 + "/citation", expected=204, method="DELETE")
        assert b.request(p1)["citation"] == {"state": "unavailable"}
        assert b.request(qpath)["citation"]["body"] == f1["body"]
        a.request(p1 + "/withdraw", {}, 204)
        a.request(p1 + "/withdraw", {}, 204)
        b.request(p1, expected=404)
        b.request(p1 + "/comments", expected=404)
        b.request(comments + m["id"], expected=404)
        assert b.request(qpath)["citation"] == {"state": "unavailable"}
        assert b.request(qpath)["body"] == quote_post["body"]
        assert b.request(p2)["citation"]["state"] == "available"
        assert under1["id"] not in json.dumps(b.request(BASE + "comments"))
        assert f1["id"] not in json.dumps(b.request(posts))
        print(
            "PASS distinct roots, parent replies, article/selection comments, detach vs withdrawal, cascaded redaction and policy tightening"
        )
        # Tiny valid PNG with no user-provided metadata.
        img = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        original = send(b, dict(kind="original", body="原创图文实测", image=img))
        photo = posts + "/" + original["id"]
        assert a.request(photo + "/image").startswith(b"\xff\xd8")
        snapshot(
            a,
            dict(
                kind="original", body="拒绝伪造图片", image=base64.b64encode(b"bad image").decode()
            ),
            422,
        )
        admin.request(photo + "/hide", {}, 204)
        a.request(photo + "/image", expected=404)
        a.request(photo, expected=404)
        versions(admin, a, b)
        policy(admin, sid, True, 300)
        print("PASS original image, admin removal, article", CID)
    finally:
        for d in devices:
            d.request("/v1/auth/logout", {})


def versions(admin, a, b):
    label = "cv23" + uid().replace("-", "")[:10]
    sid = ingest(
        admin, "sources", dict(platform="x", handle=label, display_name=label, scope="personal")
    )["id"]
    policy(admin, sid, True, 300)
    sample = a.request("/v2/contents/" + CID)
    line = next(
        r["text"]
        for r in sample["content_blocks"]
        if r["type"] == "paragraph" and len(r["text"]) > 18
    )

    def stage(title, text):
        doc = dict(
            source_ref=sid,
            platform="x",
            external_content_id=label,
            retention_basis="仅隔离副本验收",
            title=title,
            body_text=text,
            source_url="https://example.org/" + label,
        )
        ingest(admin, f"sources/{sid}/inputs", dict(operation_id=uid(), document=doc))
        ingest(admin, f"sources/{sid}/sync", dict(operation_id=uid()))

    stage(label, line)
    cid = admin.request("/v1/contents?query=" + label)["items"][0]["id"]
    b.request("/v2/contents/" + cid, expected=404)
    b.request(BASE + f"articles/{cid}/comments", expected=404)
    mark = admin.request(
        f"/v1/knowledge/articles/{cid}/highlights",
        dict(
            operation_id=uid(),
            version=1,
            segments=[dict(paragraph_id="p1", start=1, end=16, selected_text=line[1:16])],
        ),
        201,
    )
    excerpt = send(
        admin,
        dict(
            kind="quote_highlight",
            content_id=cid,
            source_id=sid,
            version=1,
            highlight_id=mark["id"],
            highlight_revision=1,
            body=label,
        ),
    )
    path = BASE + "posts/" + excerpt["id"]
    stage(label + " 新版", "修订后移除了原文")
    card = b.request(path)["citation"]
    assert card["version"] == 1 and card["title"] == label and card["quoted_text"] == line[1:16]
    assert "content_id" not in card and "source_url" not in card and not card["can_read"]
    assert admin.request(path)["citation"]["content_id"] == cid
    assert admin.request("/v2/contents/" + cid)["version"] == 2
    ingest(
        admin,
        f"sources/{sid}/retention/body",
        dict(storage_allowed=False, basis="仅隔离复本撤回正文"),
        method="PUT",
    )
    assert b.request(path)["citation"] == {"state": "unavailable"}
    print(
        "PASS four explicit actions: private source, reader URL redaction, historical version snapshot, withdrawal of body permission"
    )


if __name__ == "__main__":
    main()
