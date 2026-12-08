import { cp, mkdir } from "node:fs/promises";
const out = new URL("../dist/", import.meta.url);
await mkdir(out, { recursive: true });
await cp(new URL("../web/", import.meta.url), out, { recursive: true });
console.log("静态前端已生成到 dist/");
