// Runs only in tabs created for this job. Chrome handles the site's authentication.
export const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

export async function readPage(tabId, adapter, args, targetUrl, signal, report) {
  let deadline = Date.now() + 25000;
  let loginDeadline;
  while (Date.now() < deadline) {
    signal.throwIfAborted();
    const tab = await chrome.tabs.get(tabId);
    if (tab.status === "complete" && tab.url && tab.url !== "about:blank" && !tab.pendingUrl) {
      const url = new URL(tab.url);
      if (url.origin !== adapter.origin) throw new Error("采集页离开了平台域名");
      const [{result}] = await chrome.scripting.executeScript({
        target: {tabId}, func: adapter.read, args
      });
      if (result.state === "login") {
        if (!loginDeadline) {
          loginDeadline = Date.now() + 300000;
          await chrome.tabs.update(tabId, {active: true});
          report("请在小红书标签页完成登录，成功后会自动继续");
        }
        deadline = loginDeadline;
      } else if (result.state === "ready") {
        return result;
      } else if (result.state === "blocked") {
        throw new Error("小红书页面提示访问受限或内容不可用");
      } else if (loginDeadline) {
        deadline = Date.now() + 25000;
        loginDeadline = undefined;
        if (url.pathname !== new URL(targetUrl).pathname) {
          await chrome.tabs.update(tabId, {url: targetUrl});
        }
      }
    }
    await delay(500);
  }
  throw new Error("等待登录或内容加载超时。已保存的笔记可在下次继续使用");
}
