// Screenshots (deviceScaleFactor 2) of every member e-mail captured by the harness mailpit, as the HTML part renders.
//   MP=http://localhost:58025 SHOTS=/mnt/project-files/agora-engine-brand node scripts/mail_shots.mjs
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const MP = process.env.MP || "http://localhost:58025";
const SHOTS = process.env.SHOTS || "/tmp/agora-engine-brand";
mkdirSync(SHOTS, { recursive: true });
const { messages } = await (await fetch(`${MP}/api/v1/messages?limit=200`)).json();
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 760, height: 1000 }, deviceScaleFactor: 2 });
let n = 0;
for (const m of messages.reverse()) {
  if (m.From.Address === "admin@localhost") continue;
  const slug = m.Subject.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 50);
  const engine = /chat\.localhost/.test(m.From.Address) ? "chat" : "feed";
  await page.goto(`${MP}/view/${m.ID}.html`, { waitUntil: "load", timeout: 15000 }).catch(() => undefined);
  const file = `${SHOTS}/mail-${engine}-${String(++n).padStart(2, "0")}-${slug}.png`;
  await page.screenshot({ path: file, fullPage: true });
  console.log(file);
}
await browser.close();
