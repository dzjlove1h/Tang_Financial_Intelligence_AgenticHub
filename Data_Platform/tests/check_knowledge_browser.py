"""Exercise actual selection, persistence and jump behavior in three Chromium contexts."""

import argparse
from pathlib import Path
from uuid import uuid4

from playwright.sync_api import sync_playwright

from tests.check_knowledge import CREDS, K, example, login, require_replica, revision, state

OUT = Path(".local/k21/screens")
SELECT = """([p,q,start,end,reverse])=>{
const locate=(id,at)=>{
  const p=document.querySelector('.prose [data-pid="'+id+'"]');
  const nodes=document.createTreeWalker(p,NodeFilter.SHOW_TEXT);
  let offset=at<0 ? Array.from(p.textContent).length+at : at;
  while(nodes.nextNode()){
    const chars=Array.from(nodes.currentNode.data);
    if(offset<=chars.length) return [nodes.currentNode,chars.slice(0,offset).join('').length];
    offset-=chars.length;
  }
  throw Error("No such offset");
};
const a=locate(p,start),b=locate(q,end);
const range=document.createRange();
range.setStart(...a); range.setEnd(...b);
const selection=getSelection();
selection.removeAllRanges();
if(reverse)selection.setBaseAndExtent(...b,...a);else selection.addRange(range);
return range.toString().length
}"""


def tap(parent, name):
    parent.get_by_role("button", name=name, exact=True).first.click()


def screen(page, label):
    page.screenshot(path=str(OUT / (label + ".png")))


def start(browser, port, name, width, errors):
    mobile = width < 500
    page = browser.new_page(
        viewport=dict(width=width, height=844), is_mobile=mobile, has_touch=mobile
    )
    page.set_default_timeout(12000)
    page.on("pageerror", lambda e: errors.append(e.name))
    page.on(
        "response",
        lambda r: errors.append((r.url.split("?")[0], r.status))
        if r.status >= 400 and not r.url.endswith("auth/session")
        else None,
    )
    page.goto(f"http://localhost:{port}/")
    rows = CREDS.read_text(encoding="utf-8-sig").splitlines()
    pw = {line.split("\t")[0]: line.split("\t")[-1] for line in rows[2:]}
    page.locator("#access [name=login]").fill(name)
    page.locator("#access [name=password]").fill(pw[name])
    page.locator("#enter").click()
    page.locator(".feed-row").first.wait_for(timeout=30000)
    page.wait_for_load_state("networkidle", timeout=45000)
    return page


def visit(page, cid):
    page.evaluate("(id)=>{location.hash='#/a/'+id}", cid)
    page.locator(".prose [data-pid]:visible").first.wait_for(timeout=25000)
    page.locator(".k-bar[aria-pressed]").first.wait_for(timeout=30000)


def select(page, p, q, a, b, reverse=False):
    page.locator(f'.prose [data-pid="{p}"]').first.scroll_into_view_if_needed()
    assert page.evaluate(SELECT, [p, q, a, b, reverse])
    page.locator(".k-picker:not([hidden])").wait_for()
    return page.locator(".k-picker")


def no_scroll(page):
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert page.evaluate(
        "[...document.querySelectorAll('.k-picker:not([hidden]),.k-panel[open]')].every(p=>p.scrollWidth<=p.clientWidth+1)"
    )


def manage(page, ctx, cid, v):
    """Exercise real folder creation, unfiling and stand-alone note editing."""
    panel = page.locator(".k-panel")
    folder = "行研 " + uuid4().hex[:6]
    page.locator(".k-bar").first.click()
    tap(panel, "＋ 新建收藏夹")
    panel.locator("input").first.fill(folder)
    tap(panel, "保存收藏夹")
    panel.get_by_text(folder, exact=True).wait_for()
    tap(panel, "确认收藏")
    page.locator(".k-bar[aria-pressed=true]").wait_for()
    saved = state(ctx, cid, v)["bookmark"]
    assert saved["folder_id"]
    page.locator(".k-bar").last.click()
    panel.locator(".k-tabs button").filter(has_text="笔记").click()
    tap(panel, "＋ 写文章笔记")
    panel.locator("textarea").fill(folder + " 一")
    tap(panel, "保存笔记")
    tap(panel, "仅自己可见")
    page.locator(".k-bar").last.click()
    panel.locator(".k-tabs button").filter(has_text="笔记").click()
    panel.get_by_text(folder + " 一", exact=True).wait_for()
    panel.locator(".k-note").filter(has_text=folder).get_by_text("编辑笔记").click()
    panel.locator("textarea").fill(folder + " 二")
    tap(panel, "保存笔记")
    panel.get_by_text(folder + " 二", exact=True).wait_for()
    panel.locator(".k-note").filter(has_text=folder).get_by_text("编辑笔记").click()
    tap(panel, "删除笔记")
    tap(panel, "确认删除")
    panel.locator(".k-tabs button").first.wait_for()
    tap(panel, "关闭")
    page.evaluate("location.hash='#/me'")
    tap(page, "收藏夹")
    panel.locator(".k-record").filter(has_text=folder).get_by_text("编辑").click()
    panel.locator("input").first.fill(folder + " 调整")
    tap(panel, "保存收藏夹")
    panel.get_by_text(folder + " 调整", exact=True).wait_for()
    tap(panel, folder + " 调整")
    panel.locator(".k-record").first.wait_for()
    assert panel.locator("select").input_value() == saved["folder_id"]
    assert panel.locator(".k-record").count() == 1
    tap(panel, "管理收藏夹")
    panel.locator(".k-record").filter(has_text=folder).get_by_text("编辑").click()
    tap(panel, "删除收藏夹")
    tap(panel, "确认删除")
    tap(panel, "未分类")
    assert not state(ctx, cid, v)["bookmark"]["folder_id"]
    panel.locator(".k-record").first.wait_for()
    tap(panel, "关闭")
    visit(page, cid)
    page.locator(".k-bar[aria-pressed=true]").click()
    tap(panel, "取消收藏")
    page.locator(".k-bar[aria-pressed=false]").wait_for()
    assert not state(ctx, cid, v)["bookmark"]
    print(
        "PASS UI create, rename and remove folder, unfile, cancel bookmark, create/update/delete article note"
    )


def mixed(page, ctx, doc):
    """Select across an actual image and verify that removing only the new ink keeps markup."""
    blocks = doc["content_blocks"]
    ps = [(i, b) for i, b in enumerate(blocks) if b["type"] == "paragraph" and b["text"].strip()]
    pair = next(
        (
            (left, right)
            for (i, left), (j, right) in zip(ps, ps[1:])
            if any(b["type"] == "image" for b in blocks[i + 1 : j])
            and len(left["text"]) >= 4
            and len(right["text"]) >= 4
        ),
        None,
    )
    if not pair:
        return
    cid, v = doc["id"], doc["version"]
    before = state(ctx, cid, v)
    left, right = pair
    original = page.locator(".prose img,.prose a,.prose mark").count()
    tap(select(page, left["id"], right["id"], -4, 4), "划线")
    page.wait_for_function(
        "(n)=>document.querySelectorAll('.k-bar')[1].innerText.endsWith(' '+n)",
        arg=len(before["highlights"]) + 1,
    )
    item = next(
        h
        for h in state(ctx, cid, v)["highlights"]
        if h["id"] not in {r["id"] for r in before["highlights"]}
    )
    assert item["quote"] == left["text"][-4:] + "\n" + right["text"][:4]
    assert original > 0 and original == page.locator(".prose img,.prose a,.prose mark").count()
    ctx.request(
        K + "/highlights/" + item["id"], expected=204, method="DELETE", headers=revision(item)
    )
    print("PASS real inline media", left["id"], right["id"])


def check(browser, port, replica):
    a, b = login(port, "reader.chen"), login(port, "reader.lin")
    pages = []
    errors = []
    note = "跨端验收 " + uuid4().hex[:8]
    created = []
    try:
        doc, x, y = example(a, b)
        cid, v = doc["id"], doc["version"]
        p, q = x["id"], y["id"]
        print("UI sample", cid, v, p, q)
        phone = start(browser, port, "reader.chen", 390, errors)
        pages.append(phone)
        visit(phone, cid)
        bar = select(phone, p, q, -9, 10, True)
        tap(bar, "蓝色")
        no_scroll(phone)
        screen(phone, "phone-choice")
        tap(bar, "写笔记")
        box = phone.locator(".k-panel")
        box.locator("textarea").fill(note)
        screen(phone, "phone-writing")
        tap(box, "保存笔记")
        tap(box, "仅自己可见")
        phone.locator(".k-ink[data-color=blue]").first.wait_for()
        data = state(a, cid, v)
        n = next(r for r in data["notes"] if r["body"] == note)
        first = n["highlight_id"]
        created.append(first)
        tap(select(phone, q, q, 3, 14), "粉色")
        tap(bar, "划线")
        phone.locator(".k-ink[data-overlap]").first.wait_for()
        ids = phone.locator(".k-ink[data-overlap]").first.get_attribute("data-marks").split()
        assert first in ids and len(ids) == 2
        created.append(next(h for h in ids if h != first))
        assert not any(h["id"] in ids for h in state(b, cid, v)["highlights"])
        phone.reload()
        phone.locator(".k-ink[data-overlap]").first.wait_for()
        phone.locator(".k-ink[data-overlap]").first.click()
        box.get_by_text("重叠划线", exact=True).wait_for()
        screen(phone, "phone-overlap")
        tap(box, "关闭")
        desk = start(browser, port, "reader.chen", 1280, errors)
        pages.append(desk)
        visit(desk, cid)
        ink = desk.locator('[data-marks~="' + first + '"]')
        ink.first.wait_for()
        expected = x["text"][-9:] + y["text"][:10]
        assert "".join(ink.all_text_contents()) == expected
        tap(desk, "阅读设置")
        tap(desk.locator(".aa-pop"), "大")
        tap(desk.locator(".aa-pop"), "暗灰")
        tap(desk, "阅读设置")
        desk.set_viewport_size({"width": 1040, "height": 780})
        assert "".join(ink.all_text_contents()) == expected
        desk.locator(".k-bar").last.click()
        sheet = desk.locator(".k-panel")
        sheet.locator('[data-highlight="' + first + '"]').get_by_text("编辑").click()
        sheet.get_by_text(note, exact=True).wait_for()
        no_scroll(desk)
        screen(desk, "pc-detail")
        tap(sheet, "绿色")
        tap(sheet, "保存颜色")
        desk.locator('[data-color=green][data-marks~="' + first + '"]').first.wait_for()
        phone.reload()
        phone.locator('[data-color=green][data-marks~="' + first + '"]').first.wait_for()
        phone.evaluate("location.hash='#/me'")
        tap(phone, "我的笔记")
        search = box.get_by_placeholder("搜索笔记、标题或作者")
        box.get_by_text(note, exact=True).wait_for()
        search.fill(uuid4().hex)
        box.get_by_text("没有找到匹配内容", exact=True).wait_for()
        search.fill(note)
        box.get_by_text(note, exact=True).click()
        phone.locator(".k-flash").first.wait_for()
        assert phone.evaluate(
            "document.querySelector('.k-flash').getBoundingClientRect().top < innerHeight"
        )
        no_scroll(phone)
        screen(phone, "phone-jump")
        phone.evaluate("location.hash='#/me'")
        tap(phone, "我的划线")
        box.get_by_placeholder("搜索选文、标题或作者").fill(x["text"][-9:])
        box.locator(".k-link").filter(has_text=x["text"][-9:]).first.click()
        phone.locator('.k-flash[data-marks~="' + first + '"]').first.wait_for()
        print("PASS personal search and jump from both notes and highlights")
        other = start(browser, port, "reader.lin", 390, errors)
        pages.append(other)
        visit(other, cid)
        other.locator(".k-bar").last.click()
        assert note not in other.locator(".k-panel").inner_text()
        assert other.locator('[data-marks~="' + first + '"]').count() == 0
        print(
            "PASS browser reverse selection, overlap, notes, two accounts, reload, PC, size, theme and jump"
        )
        manage(phone, a, cid, v)
        mixed(phone, a, doc)
        if replica:
            assert port == 65123
            visit(desk, replica)
            desk.locator(".k-bar").last.click()
            sheet.get_by_text("原文已变化", exact=True).first.click()
            tap(sheet, "重新关联")
            select(desk, "p1", "p1", 1, 7)
            tap(desk.locator(".k-picker"), "预览关联")
            screen(desk, "pc-relink")
            tap(sheet, "确认关联")
            desk.locator('.prose [data-pid="p1"] .k-ink').first.wait_for()
            print("PASS browser manual relink and render after version replacement")
        assert not errors, errors[:3]
    except Exception:
        print("Browser diagnostics", errors[:4])
        for page in pages:
            if page.locator("#app").count():
                screen(page, "failure-" + str(page.viewport_size["width"]))
        raise
    finally:
        for page in pages:
            try:
                page.goto(f"http://localhost:{port}/ui/account.html")
                page.locator("#exit").click()
                page.locator("#signin").wait_for()
            except Exception as error:
                print("Browser logout", type(error).__name__)
        if created:
            for h in state(a, cid, v)["highlights"]:
                if h["id"] in created:
                    a.request(
                        K + "/highlights/" + h["id"] + "?notes=delete",
                        expected=204,
                        method="DELETE",
                        headers=revision(h),
                    )
        for d in (a, b):
            d.request("/v1/auth/logout", {})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--replica-article")
    args = parser.parse_args()
    if args.replica_article:
        require_replica()
    OUT.mkdir(exist_ok=True, parents=True)
    with sync_playwright() as p:
        engine = p.chromium.launch(headless=True)
        try:
            check(engine, 65123 if args.replica_article else 4180, args.replica_article)
        finally:
            engine.close()
