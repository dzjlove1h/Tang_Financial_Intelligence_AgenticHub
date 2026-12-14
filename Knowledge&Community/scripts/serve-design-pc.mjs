// PC 运营台设计原型的本机静态服务：只提供 design-preview/pc 下的文件，不转发任何接口。
// 用法：node scripts/serve-design-pc.mjs   然后打开 http://127.0.0.1:4177/
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../design-preview/pc/", import.meta.url));
const port = Number(process.env.PORT || 4177);
const types = { ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png" };

createServer(async (request, response) => {
  const path = decodeURIComponent(new URL(request.url, "http://localhost").pathname);
  const file = normalize(path === "/" ? "index.html" : path.slice(1));
  if (file.startsWith("..")) return response.writeHead(403).end();
  try {
    const body = await readFile(root + file);
    response.writeHead(200, { "content-type": types[extname(file)] || "application/octet-stream", "cache-control": "no-store" }).end(body);
  } catch {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" }).end("没有这个文件");
  }
}).listen(port, "127.0.0.1", () => console.log(`PC 设计原型：http://127.0.0.1:${port}/`));
