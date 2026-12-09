// Public landing page + waitlist walk in MOCK mode, signed out, at 320, 768 and 1440 px wide. Checks the repo's UI
// gates on this page: no sideways scrolling, 44px touch targets for the form controls, keyboard reachability with a
// visible focus ring, labelled controls, the async result announced (role=status), the confirm and unsubscribe pages.
// Signed out needs dev auth on (otherwise mock mode signs the fixture member in and `/` goes to /home):
//   NEXT_PUBLIC_API_MOCK=1 NEXT_PUBLIC_DEV_AUTH=1 npm run build && NEXT_PUBLIC_API_MOCK=1 NEXT_PUBLIC_DEV_AUTH=1 npm start
//   AGORA_SMOKE_WEB_URL=http://localhost:3000 NODE_PATH=<dir with playwright> node web/e2e/waitlist.mock.mjs
// Env as smoke.mock.mjs: AGORA_SMOKE_WEB_URL, AGORA_SMOKE_SHOTS, AGORA_SMOKE_CHROMIUM. Exit code = failed viewports.
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const WEB = (process.env.AGORA_SMOKE_WEB_URL || "http://localhost:3000").replace(/\/$/, "");
const SHOTS = process.env.AGORA_SMOKE_SHOTS || "";
const VIEWPORTS = [
  { name: "phone-320x640", viewport: { width: 320, height: 640 }, isMobile: true, hasTouch: true },
  { name: "tablet-768x1024", viewport: { width: 768, height: 1024 }, isMobile: false, hasTouch: true },
  { name: "desktop-1440x900", viewport: { width: 1440, height: 900 }, isMobile: false, hasTouch: false },
];
const T = 20000;
const FORBIDDEN = /zulip|mastodon|\b1[38]\+?\b|years? old|\bAI\b|proven/i;

function check(cond, what) {
  if (!cond) throw new Error(what);
}

async function noSideways(page, where) {
  const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  check(over <= 1, `${where}: page scrolls sideways by ${over}px`);
}

async function targets(page, selector, where) {
  for (const box of await page.locator(selector).evaluateAll((els) => els.filter((e) => e.offsetParent !== null)
    .map((e) => { const r = e.getBoundingClientRect(); return { h: r.height, w: r.width, what: e.id || e.textContent.trim().slice(0, 30) }; }))) {
    check(box.h >= 44 - 0.5, `${where}: touch target "${box.what}" is ${box.h}px high`);
  }
}

async function focusVisible(page) {
  return page.evaluate(() => {
    const el = document.activeElement;
    if (!el || el === document.body) return false;
    const s = getComputedStyle(el);
    return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 1;
  });
}

async function walk(browser, vp) {
  const context = await browser.newContext({ viewport: vp.viewport, isMobile: vp.isMobile, hasTouch: vp.hasTouch });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e.message || e).slice(0, 200)));
  page.setDefaultTimeout(T);
  try {
    await page.goto(`${WEB}/`, { waitUntil: "networkidle" });
    await page.getByRole("heading", { level: 1, name: "Agora" }).waitFor();
    const email = page.getByLabel("E-mail address");
    await email.waitFor();
    check(!FORBIDDEN.test(await page.locator("body").innerText()), "copy rule broken on the landing page");
    await noSideways(page, "landing");
    await targets(page, ".waitlist-form button, .waitlist-form input:not([type=checkbox]), .waitlist-form select, .waitlist-form label.check", "form");
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/waitlist-${vp.name}-landing.png`, fullPage: true });

    // Keyboard: the skip link is the first stop and lands on the waitlist; the form is reachable with a visible ring.
    await page.keyboard.press("Tab");
    check((await page.evaluate(() => document.activeElement?.getAttribute("href"))) === "#waitlist", "skip link is not first");
    check(await focusVisible(page), "skip link has no visible focus");
    await page.keyboard.press("Enter");
    let reached = false;
    for (let i = 0; i < 6 && !reached; i += 1) {
      await page.keyboard.press("Tab");
      reached = (await page.evaluate(() => document.activeElement?.id)) === "wl-email";
    }
    check(reached, "the e-mail field is not reachable with Tab after the skip link");
    check(await focusVisible(page), "e-mail field has no visible focus");

    // Validation is announced, then a full sign-up is announced as a status.
    await page.getByRole("button", { name: "Join the waitlist" }).click();
    check((await page.locator(".alert[role=alert]").innerText()).includes("Enter your e-mail address"), "empty form not explained");
    await email.fill("ada@example.org");
    await page.getByLabel("Field of research").selectOption("other");
    await page.getByLabel("Your field, in a few words").fill("History of science");
    await page.getByRole("checkbox", { name: /may e-mail me at this address about Agora/ }).check();
    await page.getByRole("button", { name: "Join the waitlist" }).click();
    await page.getByRole("status").filter({ hasText: "Check your inbox" }).waitFor();
    await noSideways(page, "landing after sign-up");
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/waitlist-${vp.name}-done.png` });

    // Confirm page: the token in the fragment is read and removed; nothing happens until the button is pressed.
    await page.goto(`${WEB}/waitlist/confirm#token=nope`, { waitUntil: "networkidle" });
    const confirm = page.getByRole("button", { name: "Confirm my place" });
    await confirm.waitFor();
    check(new URL(page.url()).hash === "", "token stays in the address bar");
    await targets(page, ".waitlist-form button", "confirm");
    await confirm.click();
    check((await page.locator(".alert[role=alert]").innerText()).includes("not valid"), "bad confirm link not explained");
    await noSideways(page, "confirm");

    // Unsubscribe page: one press, no sign-in.
    await page.goto(`${WEB}/waitlist/unsubscribe#token=e1.sig`, { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "Delete my address" }).click();
    await page.getByRole("status").filter({ hasText: "Your address is deleted" }).waitFor();
    await noSideways(page, "unsubscribe");
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/waitlist-${vp.name}-unsubscribed.png` });
  } catch (e) {
    errors.push(String(e.message || e).split("\n")[0]);
  }
  await context.close();
  return errors;
}

if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const executablePath = process.env.AGORA_SMOKE_CHROMIUM || undefined;
const browser = await chromium.launch({ executablePath, args: ["--disable-dev-shm-usage", "--no-sandbox"] });
let failed = 0;
for (const vp of VIEWPORTS) {
  const errors = await walk(browser, vp);
  if (errors.length) {
    failed += 1;
    console.log(`FAIL ${vp.name}: ${errors.join("; ")}`);
  } else console.log(`PASS ${vp.name}`);
}
await browser.close();
console.log(`${VIEWPORTS.length - failed}/${VIEWPORTS.length} viewports passed`);
process.exit(failed);
