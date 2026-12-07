// Renders the plain-text wordmark "Agora" (no logo, system font) as transparent PNGs, used as the chat engine's
// organization logo (its own admin setting) in place of the engine's logo. Re-run only if the text or font changes:
//   node scripts/wordmark.mjs   -> assets/wordmark-day.png, assets/wordmark-night.png
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const out = new URL("../assets/", import.meta.url).pathname;
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 190, height: 100 }, deviceScaleFactor: 1 });
for (const [name, color] of [["day", "#1f2933"], ["night", "#e4e7eb"]]) {
  await page.setContent(`<html><body style="margin:0;background:transparent"><div style="height:100px;display:flex;
    align-items:center;font:600 64px system-ui,-apple-system,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;
    color:${color};letter-spacing:-1px">Agora</div></body></html>`);
  await page.screenshot({ path: `${out}wordmark-${name}.png`, omitBackground: true });
}
await browser.close();
console.log("wordmarks written to", out);
