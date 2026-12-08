export const origin = "https://www.xiaohongshu.com";
export function authorId(link) {
  const url = new URL(link);
  const match = url.pathname.match(/^\/user\/profile\/([a-f0-9]{24})\/?$/);
  if (url.origin !== origin || url.username || url.password || !match) {
    throw new Error("请输入小红书作者主页完整链接");
  }
  return match[1];
}

// Injected in Chrome's isolated world. Keep all DOM selectors inside this adapter.
export function read(mode, author, noteId) {
  const visible = node => Boolean(node?.getClientRects().length);
  const text = node => node?.innerText?.trim() || "";
  if ([...document.querySelectorAll(".login-container, .login-modal, [role=dialog]")]
    .some(node => visible(node) && /登录|扫码/.test(text(node))) || location.pathname.startsWith("/login")) {
    return {state: "login"};
  }
  const notice = text(document.body).slice(0, 700);
  if (/安全验证|访问频次异常|当前笔记暂时无法浏览|此内容不可见/.test(notice)) {
    return {state: "blocked"};
  }
  if (mode === "list") {
    if (location.pathname.replace(/\/$/, "") !== "/user/profile/" + author) return {state: "loading"};
    const links = new Map();
    for (const a of document.querySelectorAll("section.note-item a[href], .note-item a.cover[href]")) {
      const url = new URL(a.href);
      if (url.origin !== location.origin) continue;
      const match = url.pathname.match(/^\/(?:explore|discovery\/item|user\/profile\/([a-f0-9]{24}))\/([a-f0-9]{24})\/?$/);
      if (match && (!match[1] || match[1] === author)) links.set(match[2], a.href);
    }
    if (links.size) return {state: "ready", links: [...links]};
  } else {
    const root = document.querySelector("#noteContainer, .note-container");
    const pathId = location.pathname.split("/").filter(Boolean).at(-1);
    if (!visible(root) || pathId !== noteId) return {state: "loading"};
    const byline = root.querySelector(".author-wrapper a[href*='/user/profile/'], .author-container a[href*='/user/profile/']");
    if (!byline) return {state: "loading"};
    if (new URL(byline.href).pathname.replace(/\/$/, "") !== "/user/profile/" + author) {
      return {state: "blocked"};
    }
    const title = text(root.querySelector("#detail-title, .title"));
    const body = text(root.querySelector("#detail-desc, .desc"));
    const media = (selector, field) => [...new Set([...root.querySelectorAll(selector)]
      .map(node => node[field] || node.src).filter(url => /^https?:\/\//i.test(url)))];
    const images = media(".swiper-slide img, .note-slider img", "currentSrc");
    const videos = media("video, video source", "currentSrc");
    if (body || images.length || videos.length || root.querySelector("video")) {
      return {state: "ready", observation: {title, body_text: body, images, videos,
        has_video_player: !!root.querySelector("video"), observed_at: new Date().toISOString(),
        source_url: location.origin + "/explore/" + noteId}};
    }
  }
  const loginButton = [...document.querySelectorAll("button, [role=button]")]
    .some(node => visible(node) && /^(登录|立即登录|登录后查看)$/.test(text(node)));
  return {state: loginButton ? "login" : "loading"};
}
