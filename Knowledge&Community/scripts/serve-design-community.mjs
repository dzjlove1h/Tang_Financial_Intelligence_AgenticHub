// 移动端「企业广场 / 我的 / 身份权限」设计预览的本机静态服务：只提供 design-preview/mobile-community 下的文件，不转发任何接口。
// 用法：node scripts/serve-design-community.mjs   然后打开 http://127.0.0.1:4175/（评审台）或 /app.html（手机直接打开）
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, normalize } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../design-preview/mobile-community/", import.meta.url));
const port = Number(process.env.PORT || 4175);
const host = process.env.HOST || "127.0.0.1";
const types = {
  ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml",
  ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp",
};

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
}).listen(port, host, () => console.log(`移动端社区设计预览：http://${host}:${port}/`));
