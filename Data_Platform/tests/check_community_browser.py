"""Real member browser acceptance. Publications and permission changes only on the isolated API."""

from pathlib import Path

from playwright.sync_api import sync_playwright

from tests.check_community import CID, PORT
from tests.check_knowledge import login, require_replica, uid
from tests.check_knowledge_browser import no_scroll, select, start, tap, visit

OUT = Path(".local/k23/screens")


def shot(page, name):
    no_scroll(page)
    page.screenshot(path=str(OUT / (name + ".png")))


def open_plaza(page):
    page.evaluate("location.hash='#/plaza'")
    page.locator(".c-timeline").wait_for()


def fill_preview(page, label, initial=""):
    panel = page.locator(".c-panel")
    box = panel.locator("textarea")
    box.wait_for()
    assert box.input_value() == initial
    box.fill(label)
    tap(panel, "预览发布")
    panel.get_by_text("发布预览", exact=True).wait_for()
    return panel


def publish(page):
    panel = page.locator(".c-panel")
    tap(panel, "确认发布")
    panel.get_by_text("观点讨论", exact=True).wait_for()
    return panel.locator(".c-post").get_attribute("data-post")


def exercise(browser):
    errors = []
    pages = []
    prefix = uid()[:6]
    private = "私有研究记录 " + prefix
    published = "可见的公开观点 " + prefix
    a = login(PORT, "reader.chen")
    try:
        doc = a.request("/v2/contents/" + CID)
        x, y = [
            r["id"] for r in doc["content_blocks"] if r["type"] == "paragraph" and r["text"].strip()
        ][:2]
        phone = start(browser, PORT, "reader.chen", 390, errors)
        phone.set_default_timeout(45000)
        pages.append(phone)
        visit(phone, CID)
        bar = select(phone, x, y, -7, 8, True)
        shot(phone, "phone-selection")
        tap(bar, "写笔记")
        pane = phone.locator(".k-panel")
        pane.locator("textarea").fill(private)
        with phone.expect_response(lambda r: r.url.endswith("/highlights") and r.status == 201):
            tap(pane, "保存笔记")
        tap(pane, "仅自己可见")
        state = a.request("/v1/knowledge/articles/" + CID + "/state?version=1")
        h = next(n["highlight_id"] for n in state["notes"] if n["body"] == private)
        phone.locator('[data-marks~="' + h + '"]').first.wait_for()
        phone.locator(".k-bar").last.click()
        pane.locator('[data-highlight="' + h + '"]').get_by_text("编辑").click()
        tap(pane, "分享到企业广场")
        sheet = fill_preview(phone, published, initial=private)
        assert private not in sheet.inner_text() and sheet.locator("blockquote").count() == 1
        shot(phone, "phone-preview")
        tap(sheet, "返回修改")
        assert sheet.locator("textarea").input_value() == published
        tap(sheet, "预览发布")
        pid = publish(phone)
        assert private not in sheet.inner_text()
        tap(sheet, "关闭讨论")
        print("PASS phone explicit sharing without private note", pid)
        desk = start(browser, PORT, "reader.lin", 1280, errors)
        desk.set_default_timeout(45000)
        pages.append(desk)
        open_plaza(desk)
        card = desk.locator('[data-post="' + pid + '"]')
        card.get_by_text(published, exact=True).wait_for()
        assert private not in desk.locator("#plaza").inner_text()
        shot(desk, "desktop-plaza")
        with desk.expect_response(
            lambda r: r.url.endswith(f"/v2/contents/{CID}/versions/1") and r.status == 200
        ):
            tap(card, "查看发布时原文")
        desk.locator(".prose [data-pid]:visible").first.wait_for()
        assert desk.url.endswith(f"#/a/{CID}/v/1")
        open_plaza(desk)
        print("PASS historical V2 article from the published card")
        tap(card, "讨论 0")
        dialog = desk.locator(".c-panel")
        tap(dialog, "写评论")
        dialog.locator("textarea").fill("引用帖下的评论 " + prefix)
        tap(dialog, "发表评论")
        dialog.get_by_text("引用帖下的评论 " + prefix, exact=True).wait_for()
        tap(dialog, "引用观点")
        fill_preview(desk, "继续讨论 " + prefix)
        quote = publish(desk)
        assert dialog.locator("blockquote").inner_text() == published
        shot(desk, "desktop-quote")
        tap(dialog, "关闭讨论")
        open_plaza(phone)
        entry = phone.locator('[data-post="' + pid + '"]')
        tap(entry, "讨论 1")
        tap(sheet, "回复")
        sheet.locator("textarea").fill("回应帖子讨论 " + prefix)
        tap(sheet, "发表回复")
        sheet.get_by_text("回应帖子讨论 " + prefix, exact=True).wait_for()
        shot(phone, "phone-thread")
        sheet.locator(".c-post summary").click()
        tap(sheet.locator(".c-post"), "撤回")
        tap(sheet, "确认撤回")
        sheet.wait_for(state="hidden")
        desk.reload()
        quoted = desk.locator('#plaza [data-post="' + quote + '"]')
        quoted.get_by_text("引用已失效").wait_for()
        assert published not in desk.locator("#plaza").inner_text()
        print("PASS two browsers, independent thread, replies, quote and withdrawn source")
        visit(phone, CID)
        tap(select(phone, x, x, -13, -2), "写笔记")
        pane.locator("textarea").fill("选句后发表 " + prefix)
        tap(pane, "保存笔记")
        tap(pane, "公开给同事")
        pane.wait_for(state="hidden")
        tap(phone, "文章评论与转发")
        sheet.get_by_text("选句后发表 " + prefix, exact=True).wait_for()
        tap(sheet, "写评论")
        sheet.locator("textarea").fill("直接评论 " + prefix)
        tap(sheet, "发表评论")
        sheet.get_by_text("直接评论 " + prefix, exact=True).wait_for()
        assert "回应帖子讨论 " + prefix not in sheet.inner_text()
        shot(phone, "phone-comments")
        tap(sheet, "转发到广场")
        fill_preview(phone, "转发与讨论 " + prefix)
        forward = publish(phone)
        assert forward != pid and sheet.locator(".c-comment").count() == 0
        tap(sheet, "关闭讨论")
        tap(phone, "文章评论与转发")
        tap(sheet, "相关观点")
        sheet.get_by_text("转发与讨论 " + prefix, exact=True).wait_for()
        tap(sheet, "关闭讨论")
        phone.evaluate("location.hash='#/me'")
        tap(phone, "我的评论")
        phone.locator("#plaza").get_by_text("直接评论 " + prefix, exact=True).wait_for()
        tap(phone, "我的发布")
        phone.locator("#plaza").get_by_text("转发与讨论 " + prefix, exact=True).wait_for()
        print("PASS public note, direct comment, forward, related posts and personal tabs")
        admin = start(browser, PORT, "demo.admin", 390, errors)
        admin.set_default_timeout(45000)
        pages.append(admin)
        visit(admin, CID)
        tap(admin, "文章评论与转发")
        panel = admin.locator(".c-panel")
        panel.locator("button").filter(has_text="引用许可 ·").first.click()
        panel.locator("input[type=number]").fill("280")
        panel.locator("textarea").fill("本次仅在隔离副本验收")
        shot(admin, "admin-permission")
        tap(panel, "确认保存许可")
        panel.locator("button").filter(has_text="引用许可 ·").first.wait_for()
        assert (
            a.request("/v1/community/articles/" + CID + "/permissions")["items"][0]["max_excerpt"]
            == 280
        )
        assert not errors, errors[:5]
        print("PASS admin-only policy control, no browser or HTTP errors")
    except Exception:
        print("Errors", errors[:8])
        for n, page in enumerate(pages):
            page.screenshot(path=str(OUT / f"error{n}.png"))
        raise
    finally:
        a.request("/v1/auth/logout", {})
        for page in pages:
            session = page.request.get(f"http://localhost:{PORT}/v1/auth/session")
            if session.status == 200:
                response = page.request.post(
                    f"http://localhost:{PORT}/v1/auth/logout",
                    headers={
                        "Origin": f"http://localhost:{PORT}",
                        "X-CSRF-Token": session.json()["csrf_token"],
                        "X-Session-ID": session.json()["session_id"],
                    },
                    data={},
                )
                if response.status != 200:
                    print("Session cleanup", response.status)


if __name__ == "__main__":
    require_replica()
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            exercise(browser)
        finally:
            browser.close()
