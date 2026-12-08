const fs = require("node:fs");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf8").replace(/^\uFEFF/, ""));
  const browser = await chromium.launch({
    channel: process.env.TEST_BROWSER || "msedge",
    args: ["--autoplay-policy=no-user-gesture-required"],
  });
  try {
    const page = await browser.newPage();
    await page.goto(new URL("/ui/", input.url).href);
    const duration = await page.evaluate(async ({url, authorization}) => {
      const response = await fetch(url, { headers: { Authorization: authorization } });
      if (!response.ok) throw new Error("Audio playback request failed");
      const context = new AudioContext();
      try {
        await context.resume();
        const buffer = await context.decodeAudioData(await response.arrayBuffer());
        if (!buffer.getChannelData(0).some(value => Math.abs(value) > 0.001)) {
          throw new Error("Decoded recording was silent");
        }
        const source = context.createBufferSource();
        source.buffer = buffer;
        source.connect(context.destination);
        await new Promise(resolve => { source.onended = resolve; source.start(); });
        return buffer.duration;
      } finally {
        await context.close();
      }
    }, input);
    assert(duration > 0);
    console.log("PASS Edge decoded and played " + duration.toFixed(2) + " seconds of speech");
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; });
