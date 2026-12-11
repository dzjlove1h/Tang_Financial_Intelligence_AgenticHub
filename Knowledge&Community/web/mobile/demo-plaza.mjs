// 企业广场演示数据：由 /demo-samples.js 注入全局 samples。
let demoSamples;

export function loadSamples() {
  demoSamples ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "/demo-samples.js";
    script.addEventListener("load", () => resolve(samples), { once: true });
    script.addEventListener("error", () => {
      script.remove();
      demoSamples = null;
      reject(new Error("Demo samples unavailable"));
    }, { once: true });
    document.head.append(script);
  });
  return demoSamples;
}
