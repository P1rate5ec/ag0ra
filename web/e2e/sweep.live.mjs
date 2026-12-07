// Live API sweep against a real deployment: one fresh Keycloak member signs in through the web app, then calls every
// GET route of the API that needs no path parameter (list in AGORA_LIVE_ROUTES, a JSON array of paths under /v1,
// made by infra/deploy/test-server/e2e.sh from the running API). Reports each 5xx and network failure; 401/403/404/422
// are listed as "refused" (expected for staff routes, flags or missing query parameters). Exit code = number of 5xx.
//   AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_WEB_PASSWORD, AGORA_LIVE_ADA, AGORA_LIVE_ROUTES
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const env = process.env;
const [WEB, API, KC, PASSWORD, USER, ROUTES] = [env.AGORA_LIVE_WEB_URL, env.AGORA_LIVE_API_URL, env.AGORA_LIVE_KEYCLOAK_URL,
  env.AGORA_LIVE_WEB_PASSWORD, env.AGORA_LIVE_ADA, env.AGORA_LIVE_ROUTES];
if (!(WEB && API && KC && PASSWORD && USER && ROUTES)) { console.log("SKIP: needs a deployment (e2e.sh sweep)"); process.exit(0); }
const { chromium } = require("playwright");
// The feed callback is a browser redirect to the feed engine (fetch cannot follow it cross-origin): not an API read.
const routes = JSON.parse(readFileSync(ROUTES, "utf8")).filter((p) => p !== "/account/feed/callback");

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
const page = await (await browser.newContext()).newPage();
await page.goto(`${WEB}/signin`);
await page.getByRole("button", { name: "Sign in", exact: true }).click();
await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
await page.fill("#username", USER); await page.fill("#password", PASSWORD); await page.click("#kc-login");
await page.getByText("One quick check").waitFor({ timeout: 30000 });
await page.getByLabel("Date of birth").fill("1990-04-12");
await page.getByRole("button", { name: "Continue" }).click();
await page.waitForURL(/\/onboarding|\/home|\/discover/, { timeout: 20000 });

const res = await page.evaluate(async ({ api, routes }) => {
  const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
  const out = [];
  for (const p of routes) {
    try {
      const r = await fetch(`${api}/v1${p}`, { headers: { Authorization: `Bearer ${s?.accessToken}` } });
      out.push([p, r.status, r.status >= 500 ? (await r.text()).slice(0, 200) : ""]);
    } catch (e) { out.push([p, 0, String(e)]); }
  }
  return out;
}, { api: API, routes });
const by = (f) => res.filter(f);
const ok = by(([, c]) => c >= 200 && c < 300), refused = by(([, c]) => c >= 400 && c < 500), bad = by(([, c]) => c === 0 || c >= 500);
console.log(`routes ${res.length}: ok ${ok.length}, refused ${refused.length}, errors ${bad.length}`);
for (const [p, c] of refused) console.log(`refused ${c} ${p}`);
for (const [p, c, b] of bad) console.log(`ERROR ${c} ${p} ${b}`);
await browser.close();
process.exit(bad.length);
