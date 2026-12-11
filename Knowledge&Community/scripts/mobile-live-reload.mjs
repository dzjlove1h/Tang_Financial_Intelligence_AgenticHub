import { watch } from "node:fs";

export function watchMobileSources(appRoot, previewRoot) {
  const clients = new Set();
  const styles = new Set();
  let reload = false;
  let timer;

  function flush() {
    const update = reload ? { reload: true } : { styles: [...styles] };
    const message = `data: ${JSON.stringify(update)}\n\n`;
    for (const client of clients) client.write(message);
    styles.clear();
    reload = false;
  }

  function queue(style) {
    if (style) styles.add(style);
    else reload = true;
    clearTimeout(timer);
    timer = setTimeout(flush, 75);
    timer.unref();
  }

  const watchers = [
    watch(appRoot, { persistent: false }, (_, name) => {
      if (name?.endsWith(".css")) queue(`/mobile/${name}`);
      else if (!name || name === "index.html" || name.endsWith(".mjs")) queue();
    }),
    watch(previewRoot, { persistent: false, recursive: true }, (_, name) => {
      if (name === "mobile.css") queue("/mobile-theme.css");
      else if (!name || ["identity.js", "samples.js", "tang-sail.svg"].includes(name.split(/[/\\]/).at(-1))) queue();
    }),
  ];

  return {
    connect(response) {
      response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store" });
      response.write(": connected\n\n");
      clients.add(response);
      response.once("close", () => clients.delete(response));
    },
    close() {
      for (const watcher of watchers) watcher.close();
      clearTimeout(timer);
    },
  };
}
