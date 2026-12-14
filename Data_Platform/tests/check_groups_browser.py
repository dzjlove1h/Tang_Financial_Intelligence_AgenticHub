"""Group creation, publishing and live removal, using three real member sessions."""

from pathlib import Path

from playwright.sync_api import sync_playwright

from tests.check_activity_browser import me
from tests.check_community import CID, PORT
from tests.check_community_browser import open_plaza
from tests.check_knowledge import require_replica, uid
from tests.check_knowledge_browser import no_scroll, start, tap, visit

OUT = Path(".local/kg/screens")


def screen(page, name):
    no_scroll(page)
    page.screenshot(path=str(OUT / (name + ".png")))


def exercise(browser):
    errors = []
    pages = []

    def enter(user, width):
        page = start(browser, PORT, user, width, errors)
        pages.append(page)
        page.set_default_timeout(32000)
        return page

    try:
        token = uid()[:6]
        name = "利率与信贷 " + token
        subject = "关注存款重定价对银行息差的影响。 #利率观察 " + token
        note = "补记一次真实文章的组内评论 " + token
        admin = enter("demo.admin", 1280)
        manager = admin.locator(".c-panel")
        me(admin)
        tap(admin, "群组管理")
        tap(manager, "新建群组")
        manager.get_by_placeholder("群组名称").fill(name)
        for login in ["reader.chen", "reader.lin"]:
            manager.locator(".g-person").filter(has_text=login).locator("input").check()
        screen(admin, "roster")
        tap(manager, "核对名单")
        with admin.expect_response(
            lambda r: r.url.endswith("/groups") and r.status == 201
        ) as result:
            tap(manager, "确认保存")
        group = result.value.json()["id"]
        line = manager.locator(".g-entry").filter(has_text=name)
        line.get_by_text("未加入", exact=False).wait_for()
        phone = enter("reader.chen", 390)
        pane = phone.locator(".c-panel")
        open_plaza(phone)
        phone.get_by_label("广场范围", exact=True).select_option(group)
        tap(phone.locator("#plaza-tabs"), "＋ 发布")
        assert pane.get_by_label("发布范围").input_value() == group
        pane.locator("textarea").fill(subject)
        tap(pane, "预览发布")
        pane.get_by_text("可见范围 · 仅群组 · " + name, exact=True).wait_for()
        screen(phone, "preview")
        with phone.expect_response(lambda r: r.url.endswith("/posts") and r.status == 201) as post:
            tap(pane, "确认发布")
        assert post.value.json()["group_id"] == group
        tap(pane, "引用观点")
        assert pane.get_by_label("发布范围").is_disabled()
        tap(pane, "关闭讨论")
        visit(phone, CID)
        tap(phone, "文章评论与转发")
        tap(pane, "写评论")
        pane.get_by_label("发布范围").select_option(group)
        pane.locator("textarea").fill(note)
        tap(pane, "发表评论")
        tap(pane, "确认评论")
        pane.get_by_text(note, exact=True).wait_for()
        screen(phone, "article")
        tap(pane, "关闭讨论")
        print(
            "PASS desktop roster, mobile audience preview, quote lock and real article group comment"
        )
        reader = enter("reader.lin", 1280)
        open_plaza(reader)
        sheet = reader.locator(".c-panel")
        reader.get_by_label("广场范围", exact=True).select_option(group)
        reader.get_by_label("搜索广场").fill(token)
        tap(reader.locator(".a-search"), "搜索")
        reader.get_by_text("搜索结果 · " + token, exact=True).wait_for()
        card = reader.locator('#plaza [data-post="' + post.value.json()["id"] + '"]')
        card.get_by_text(subject, exact=True).wait_for()
        screen(reader, "search")
        tap(card, "讨论 0")
        sheet.get_by_text(subject, exact=True).wait_for()
        tap(line, "编辑成员")
        manager.locator(".g-person").filter(has_text="reader.lin").locator("input").uncheck()
        tap(manager, "核对名单")
        manager.locator(".g-remove").filter(has_text="reader.lin").wait_for()
        tap(manager, "确认保存")
        line.wait_for()
        # Keep the reading tab open and untouched. Server polling must clear both layers.
        sheet.wait_for(state="hidden", timeout=22000)
        reader.get_by_text(subject, exact=True).wait_for(state="detached")
        assert group not in reader.locator(".g-filter").inner_html()
        reader.get_by_label("搜索广场").fill(token)
        tap(reader.locator(".a-search"), "搜索")
        reader.locator(".a-missing").wait_for()
        screen(reader, "removed")
        visit(reader, CID)
        tap(reader, "文章评论与转发")
        tap(sheet, "写评论")
        assert group not in sheet.get_by_label("发布范围").inner_html()
        tap(sheet, "取消")
        sheet.get_by_text("写评论", exact=True).wait_for()
        assert note not in sheet.inner_text()
        tap(line, "编辑成员")
        tap(manager, "归档群组")
        tap(manager, "确认归档")
        manager.get_by_text("群组管理", exact=True).wait_for()
        assert not errors, errors[:4]
        print(
            "PASS live removal purges open dialog, feed, search and article discussion; archive complete"
        )
    except Exception:
        print("UI errors", errors[:6])
        for i, page in enumerate(pages):
            page.screenshot(path=str(OUT / f"error{i}.png"))
        raise
    finally:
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
