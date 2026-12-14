"""Real mobile and desktop browser acceptance against the restored enterprise."""

from pathlib import Path

from playwright.sync_api import sync_playwright

from tests.check_community import BASE, PORT, send, write
from tests.check_community_browser import open_plaza
from tests.check_knowledge import login, require_replica, uid
from tests.check_knowledge_browser import no_scroll, start, tap, visit

OUT = Path(".local/k24/screens")


def shot(page, name):
    no_scroll(page)
    page.screenshot(path=str(OUT / (name + ".png")))


def me(page):
    page.evaluate("location.hash='#/me'")
    page.locator("#me .a-count").wait_for()


def long_article(actor):
    for row in actor.request("/v1/contents?limit=100")["items"]:
        if (row.get("body_chars") or 0) < 2400:
            continue
        doc = actor.request("/v2/contents/" + row["id"])
        if sum(p["type"] == "paragraph" for p in doc["content_blocks"]) >= 12:
            return row["id"]
    raise AssertionError("No long original in this backup")


def exercise(browser):
    errors = []
    pages = []
    a = login(PORT, "reader.chen")
    b = login(PORT, "reader.lin")

    def enter(name, width):
        page = start(browser, PORT, name, width, errors)
        pages.append(page)
        page.set_default_timeout(40000)
        return page

    try:
        token = uid()[:6]
        body = "海外利率下行，关注银行净息差的变化。 #宏观观察 " + token
        pid = send(b, dict(kind="original", body=body))["id"]
        cid = long_article(a)
        phone = enter("reader.chen", 390)
        pane = phone.locator(".c-panel")
        open_plaza(phone)
        tab = phone.locator("#plaza-tabs")
        tap(tab, "热门")
        phone.get_by_placeholder("搜索观点、作者或 #话题").fill(token)
        tap(phone.locator(".a-search"), "搜索")
        phone.get_by_text("搜索结果 · " + token, exact=True).wait_for()
        card = phone.locator('#plaza [data-post="' + pid + '"]')
        tap(card, "赞 0")
        card.get_by_text("已赞 1", exact=True).wait_for()
        tap(card, "收藏")
        card.get_by_text("已收藏", exact=True).wait_for()
        shot(phone, "mobile-hot")
        tap(card, "讨论 0")
        tap(pane, "写评论")
        pane.locator("textarea").fill("需要区分存量和新增业务 " + token)
        with phone.expect_response(
            lambda r: r.url.endswith("/comments") and r.status == 201
        ) as reply:
            tap(pane, "发表评论")
        parent = reply.value.json()["id"]
        response = write(b, "comments/" + parent + "/replies", "同意，可以分组对比。" + token)
        pane.get_by_text("需要区分存量和新增业务 " + token, exact=True).wait_for()
        tap(pane, "关闭讨论")
        me(phone)
        phone.locator(".a-count.has-new").wait_for()
        shot(phone, "mobile-library")
        phone.locator("#me .me-row").filter(has_text="消息中心").click()
        tap(pane, "回复")
        message = pane.locator(".a-unread").filter(has_text=token)
        message.wait_for()
        shot(phone, "mobile-messages")
        message.click()
        pane.get_by_text("评论详情", exact=True).wait_for()
        assert next(
            m
            for m in a.request(BASE + "notifications")["items"]
            if m["target_id"] == response["id"]
        )["read_at"]
        tap(pane, "关闭讨论")
        tap(phone, "收藏的讨论")
        pane.get_by_text(body, exact=True).click()
        pane.get_by_text("观点讨论", exact=True).wait_for()
        tap(pane.locator(".c-post"), "举报")
        pane.locator("textarea").fill("请核查原始口径 " + token)
        tap(pane, "提交举报")
        pane.get_by_text("观点讨论", exact=True).wait_for()
        tap(pane, "关闭讨论")
        tap(phone, "个人 Bot 检索权限")
        pane.get_by_text("私人笔记", exact=True).click()
        tap(pane, "设置授权")
        tap(pane, "确认授权")
        pane.get_by_text("全部撤销", exact=True).wait_for()
        shot(phone, "mobile-access")
        tap(pane, "全部撤销")
        pane.get_by_text("尚未授权", exact=True).wait_for()
        tap(pane, "关闭讨论")
        print(
            "PASS browser search, hot, like, private save, message deep link, report, permissions"
        )
        url = "/v1/knowledge/articles/" + cid + "/"
        a.request(BASE + "articles/" + cid + "/like", method="DELETE")
        with phone.expect_response(lambda r: r.url.endswith(url + "opens") and r.status == 200):
            visit(phone, cid)
        tap(phone, "文章评论与转发")
        tap(pane.locator(".c-options"), "赞 0")
        pane.locator(".c-options").get_by_text("已赞 1", exact=True).wait_for()
        tap(pane, "关闭讨论")
        with phone.expect_response(
            lambda r: r.url.endswith(url + "progress") and r.status == 200
        ) as sent:
            phone.mouse.move(166, 421)
            phone.mouse.wheel(
                0, int(phone.evaluate("(document.documentElement.scrollHeight-innerHeight)*0.37"))
            )
        position = sent.value.json()
        assert 1000 < position["progress"] < 9000 and position["paragraph_id"]
        desk = enter("reader.chen", 1280)
        sheet = desk.locator(".c-panel")
        me(desk)
        tap(desk, "阅读历史")
        sheet.locator(".a-resume-link").first.wait_for()
        shot(desk, "desktop-history")
        with desk.expect_response(lambda r: r.url.endswith(url + "opens") and r.status == 200):
            sheet.locator(".a-resume-link").first.click()
        desk.wait_for_function("window.scrollY>100")
        p = desk.locator('.prose [data-pid="' + position["paragraph_id"] + '"]').first
        assert p.evaluate(
            "e=>e.getBoundingClientRect().top<innerHeight && e.getBoundingClientRect().bottom>0"
        )
        shot(desk, "desktop-resumed")
        print(
            "PASS cross-device resume on real article",
            cid,
            position["paragraph_id"],
            position["progress"],
        )
        with desk.expect_response(lambda r: r.url.endswith(url + "progress") and r.status == 200):
            desk.mouse.move(600, 380)
            desk.mouse.wheel(0, 320)
        with phone.expect_response(lambda r: r.url.endswith(url + "progress") and r.status == 412):
            phone.mouse.wheel(0, 420)
        tap(phone, "跟随进度")
        assert errors == [("http://localhost:" + str(PORT) + url + "progress", 412)], errors[:4]
        errors.clear()
        print("PASS concurrent phone/PC conflict and follow remote")
        admin = enter("demo.admin", 390)
        dialog = admin.locator(".c-panel")
        me(admin)
        tap(admin, "举报管理")
        pending = dialog.locator(".a-review").filter(has_text=token)
        pending.wait_for()
        shot(admin, "admin-report")
        tap(pending, "下架内容")
        dialog.locator("textarea").fill("核查后下架本次隔离样本")
        tap(dialog, "确认处理")
        dialog.get_by_text("待处理举报", exact=True).wait_for()
        tap(dialog, "查看已处理")
        dialog.get_by_text("已下架 · 核查后下架本次隔离样本", exact=True).first.wait_for()
        me(phone)
        tap(phone, "收藏的讨论")
        pane.get_by_text("收藏的讨论", exact=True).wait_for()
        assert token not in pane.inner_text()
        assert pid not in str(a.request(BASE + "me/saves"))
        assert not errors, errors[:4]
        print("PASS report processed, invisible after hide including saved list")
    except Exception:
        print("UI errors", errors[:5])
        for i, page in enumerate(pages):
            page.screenshot(path=str(OUT / f"error{i}.png"))
        raise
    finally:
        for d in (a, b):
            d.request("/v1/auth/logout", {})
        for page in pages:
            session = page.request.get(f"http://localhost:{PORT}/v1/auth/session")
            if session.ok:
                data = session.json()
                page.request.post(
                    f"http://localhost:{PORT}/v1/auth/logout",
                    data={},
                    headers={
                        "Origin": f"http://localhost:{PORT}",
                        "X-Session-ID": data["session_id"],
                        "X-CSRF-Token": data["csrf_token"],
                    },
                )


if __name__ == "__main__":
    require_replica()
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            exercise(b)
        finally:
            b.close()
