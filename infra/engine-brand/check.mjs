// Engine-brand check (harness only): signs one Keycloak member into the chat engine and the feed engine in a real
// browser (Playwright, Chromium) and walks the main member pages, asserting that no visible text, page title, image
// alt/src, aria-label, title or placeholder contains "zulip" or "mastodon" (case-insensitive) and that no engine mascot
// image is visible. Run through check.sh (it prepares the member and sets the env below). Exit code = failed pages.
//   KC, ZEDGE, MEDGE, USERNAME, PASSWORD, CHAT_USER_ID, CHAT_CHANNEL_ID, CHAT_DM_ID, FEED_CLIENT_ID, SHOTS,
//   ENGINE_BRAND_LABEL (screenshot prefix: before | after)
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, readdirSync } from "node:fs";
import { createHash } from "node:crypto";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const env = process.env;
const { KC, ZEDGE, MEDGE, USERNAME, PASSWORD } = env;
const SHOTS = env.SHOTS || "/tmp/agora-engine-brand";
const LABEL = env.ENGINE_BRAND_LABEL || "after";
const CHAT = "https://chat.localhost";
const FEED = "https://social.localhost";
const FORBIDDEN = /zulip|mastodon/i;
// Engine artwork that carries no engine name in its file name (mascots, wordmarks, default avatars).
const ARTWORK = /elephant|mascot|friends-|zulip|mastodon|logo-symbol|wordmark|missing\.png|default_avatar|email_logo|swimming|oops\.png/i;
mkdirSync(SHOTS, { recursive: true });

// An engine artwork URL is fine when the edge answers it with one of Agora's own neutral files (e.g. the default
// avatar "missing.png" is served as the Agora placeholder): compare the served bytes with those files.
const sha = (b) => createHash("sha256").update(b).digest("hex");
const here = new URL(".", import.meta.url).pathname;
const NEUTRAL = new Set();
for (const dir of [`${here}static`, `${here}assets`, `${here}../branding/assets`]) {
  for (const f of readdirSync(dir)) if (/\.(png|svg)$/.test(f)) NEUTRAL.add(sha(readFileSync(`${dir}/${f}`)));
}
const servedCache = new Map();
async function servedNeutral(url) {
  const real = url.replace(/^https?:\/\/chat\.localhost/, ZEDGE).replace(/^https?:\/\/(social\.)?localhost(?=\/)/, MEDGE);
  if (!servedCache.has(real)) {
    const r = await fetch(real).catch(() => null);
    servedCache.set(real, !!r && r.ok && NEUTRAL.has(sha(Buffer.from(await r.arrayBuffer()))));
  }
  return servedCache.get(real);
}
const neutralSeen = new Set();

/** Same mapping as web/e2e/mvp.live.mjs: the engines' public https names are served by the plain-http harness edges.
 * The feed engine stays on social.localhost (LIVE-056). */
async function mapEngines(context) {
  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
  const map = [
    [/^https?:\/\/chat\.localhost(?=\/|$)/, ZEDGE],
    [/^https?:\/\/social\.localhost(?=\/|$)/, MEDGE],
    [/^https:\/\/localhost(?=\/|$)/, MEDGE],
    [new RegExp(`^${esc(KC)}(?=/|$)`), KC],
  ];
  for (const [re, edge] of map) {
    await context.route(re, async (route) => {
      const req = route.request();
      const url = req.url().replace(re, edge);
      const hdrs = { ...req.headers() };
      if (edge === ZEDGE) for (const k of ["origin", "referer"]) if (hdrs[k]) hdrs[k] = hdrs[k].replace(/^https:\/\/chat\.localhost/, "http://chat.localhost");
      if (edge === MEDGE) for (const k of ["origin", "referer"]) if (hdrs[k]) hdrs[k] = hdrs[k].replace(/^https:\/\/social\.localhost/, "https://localhost");
      let resp;
      try {
        resp = await route.fetch({ url, maxRedirects: 0, headers: hdrs, timeout: 60000 });
      } catch {
        await route.abort().catch(() => undefined);
        return;
      }
      const headers = { ...resp.headers() };
      const loc = headers.location;
      if (resp.status() >= 300 && resp.status() < 400 && loc) {
        const target = new URL(loc.replace(edge, req.url().match(re)[0]), req.url()).href
          .replace(/^https:\/\/localhost(?=\/|$)/, "https://social.localhost");
        const kept = Object.fromEntries(Object.entries(headers).filter(([k]) => /^set-cookie$/i.test(k)));
        const safe = target.replace(/&/g, "&amp;").replace(/"/g, "&quot;");
        await route.fulfill({ status: 200, headers: { ...kept, "content-type": "text/html" },
          body: `<meta http-equiv="refresh" content="0;url=${safe}">` }).catch(() => undefined);
        return;
      }
      await route.fulfill({ response: resp, headers }).catch(() => undefined);
    });
  }
}

/** Everything a member can see or hear (screen readers) on the page right now. */
async function visibleStrings(page) {
  return page.evaluate(() => {
    const out = [];
    const shown = (el) => {
      if (!el.getClientRects().length) return false;
      const s = getComputedStyle(el);
      return s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0;
    };
    out.push(["title", document.title]);
    out.push(["text", document.body.innerText]);
    for (const el of document.querySelectorAll("img, image, [aria-label], [title], [placeholder], input[type=submit], svg title")) {
      const host = el.tagName.toLowerCase() === "title" ? el.parentElement : el;
      if (!host || !shown(host)) continue;
      for (const a of ["alt", "aria-label", "title", "placeholder", "value"]) {
        const v = el.getAttribute(a);
        if (v) out.push([`${el.tagName.toLowerCase()}@${a}`, v]);
      }
      if (el.tagName.toLowerCase() === "title") out.push(["svg title", el.textContent]);
      const src = el.currentSrc || el.getAttribute("src") || el.getAttribute("href");
      if (/^(img|image)$/i.test(el.tagName) && src) out.push(["img@src", src]);
    }
    for (const el of document.querySelectorAll("body *")) {  // css background images (mascots are often these)
      const bg = getComputedStyle(el).backgroundImage;
      if (bg && bg !== "none" && bg.includes("url(") && shown(el)) out.push(["background", bg]);
    }
    for (const el of document.querySelectorAll("svg use")) {  // inline svg logos (<use href="#logo-symbol-...">)
      const svg = el.closest("svg");
      if (svg && shown(svg)) out.push(["svg use", el.getAttribute("href") || el.getAttribute("xlink:href") || ""]);
    }
    return out;
  });
}

const results = [];
async function checkPage(page, name, { shotName } = {}) {
  await page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => undefined);
  await page.waitForTimeout(1500);
  const file = `${SHOTS}/${LABEL}-${shotName || name}.png`;
  await page.screenshot({ path: file });
  const hits = [];
  for (const [where, v] of await visibleStrings(page)) {
    const bad = where === "img@src" || where === "background" || where === "svg use" ? ARTWORK : FORBIDDEN;
    if (!bad.test(v)) continue;
    if (where === "img@src" && (await servedNeutral(v))) { neutralSeen.add(v); continue; }
    if (where === "text") {
      for (const line of v.split("\n")) if (FORBIDDEN.test(line)) hits.push(`${where}: ${line.trim().slice(0, 140)}`);
    } else hits.push(`${where}: ${String(v).slice(0, 140)}`);
  }
  const uniq = [...new Set(hits)];
  results.push({ name, url: page.url(), ok: uniq.length === 0, hits: uniq, file });
  console.log(`${uniq.length ? "FAIL" : "PASS"} ${name}  (${page.url()})`);
  for (const h of uniq.slice(0, 25)) console.log(`     ${h}`);
}

async function keycloak(page) {
  if (await page.locator("#username").count()) {
    await page.fill("#username", USERNAME); await page.fill("#password", PASSWORD); await page.click("#kc-login");
  }
}

async function settle(page, ms = 1000) {
  await page.waitForLoadState("load").catch(() => undefined);
  await page.waitForTimeout(ms);
  await page.waitForLoadState("load").catch(() => undefined);
}

const browser = await chromium.launch();
try {
  // Logged-out pages first (a fresh context per engine)
  const anon = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 });
  await mapEngines(anon);
  const ap = await anon.newPage();
  await ap.goto(`${CHAT}/login/`); await settle(ap);
  await checkPage(ap, "chat-login");
  await ap.goto(`${CHAT}/help/`); await settle(ap, 1500);
  await checkPage(ap, "chat-help");
  await ap.goto(`${CHAT}/api/`); await settle(ap, 1500);
  await checkPage(ap, "chat-api-docs");
  await ap.goto(`${CHAT}/no-such-page/`); await settle(ap);
  await checkPage(ap, "chat-error-404");
  await ap.goto(`${FEED}/no-such-page`); await settle(ap);
  await checkPage(ap, "feed-error-404");
  await ap.goto(`${FEED}/auth/sign_in`); await settle(ap);
  await checkPage(ap, "feed-sign-in");
  await ap.goto(`${FEED}/about`); await settle(ap, 2500);
  await checkPage(ap, "feed-about-logged-out");
  await anon.close();

  const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 });
  await mapEngines(ctx);
  const page = await ctx.newPage();

  // Chat engine: SSO through Keycloak
  await page.goto(`${CHAT}/login/`); await settle(page);
  await page.locator("form[action='/accounts/login/social/oidc'] button").first().click();
  await page.waitForURL((u) => u.href.startsWith(KC) || (u.host === "chat.localhost" && !/^\/(login|complete|accounts)\//.test(u.pathname)), { timeout: 30000 });
  await keycloak(page);
  await page.waitForURL((u) => u.host === "chat.localhost" && !/^\/(login|complete)\//.test(u.pathname), { timeout: 30000 });
  await settle(page);
  const cont = page.getByRole("button", { name: "Continue" });
  if (await cont.count()) {  // the chat engine's one-time "continue as <e-mail>" page (first sign-in)
    await checkPage(page, "chat-first-login");
    await cont.click();
  }
  await page.waitForURL((u) => u.host === "chat.localhost" && !/^\/(login|complete|accounts)\//.test(u.pathname), { timeout: 30000 });
  await settle(page, 4000);
  await checkPage(page, "chat-home");
  await page.goto(`${CHAT}/#narrow/channel/${env.CHAT_CHANNEL_ID}`); await settle(page, 3000);
  await checkPage(page, "chat-channel", { shotName: "chat-group-channel" });
  await page.goto(`${CHAT}/#narrow/dm/${env.CHAT_DM_ID}`); await settle(page, 3000);
  await checkPage(page, "chat-dm", { shotName: "chat-intro-dm" });
  await page.goto(`${CHAT}/#settings/profile`); await settle(page, 2500);
  await checkPage(page, "chat-settings-profile");
  await page.goto(`${CHAT}/#settings/preferences`); await settle(page, 2500);
  await checkPage(page, "chat-settings-preferences");
  await page.goto(`${CHAT}/#settings/notifications`); await settle(page, 2500);
  await checkPage(page, "chat-settings-notifications");
  await page.goto(`${CHAT}/#organization/organization-profile`); await settle(page, 2500);
  await checkPage(page, "chat-organization-profile");
  await page.goto(`${CHAT}/#user/${env.CHAT_USER_ID}`); await settle(page, 2500);
  await checkPage(page, "chat-user-profile");
  await page.goto(`${CHAT}/`); await settle(page, 2000);
  await page.keyboard.press("Escape");
  await page.locator(".navbar-item[data-tippy-content], #help-menu, .help-menu, [aria-label='Help menu']").first().click({ timeout: 3000 }).catch(() => undefined);
  await page.waitForTimeout(800);
  await checkPage(page, "chat-help-menu");
  await page.keyboard.press("Escape");
  await page.locator("#personal-menu, .personal-menu, [aria-label='Personal menu']").first().click({ timeout: 3000 }).catch(() => undefined);
  await page.waitForTimeout(800);
  await checkPage(page, "chat-personal-menu");
  await page.keyboard.press("Escape");
  await page.locator("#gear-menu, .settings-dropdown-cog, [aria-label='Main menu']").first().click({ timeout: 3000 }).catch(() => undefined);
  await page.waitForTimeout(800);
  await checkPage(page, "chat-main-menu");
  await page.keyboard.press("Escape");

  // Feed engine: SSO through Keycloak (on social.localhost), then the OAuth consent of an app nobody authorized yet
  await page.goto(`${FEED}/auth/sign_in`); await settle(page);
  await page.locator("a.button-openid_connect, form[action*='openid_connect'] button").first().click();
  for (let i = 0; i < 8 && !/^\/(home|start|explore|web|deck|getting-started)/.test(new URL(page.url()).pathname); i++) {
    await settle(page);
    if (page.url().startsWith(KC)) await keycloak(page);
  }
  await settle(page, 4000);
  await checkPage(page, "feed-home");
  const consent = `${FEED}/oauth/authorize?client_id=${env.FEED_CLIENT_ID}&redirect_uri=${encodeURIComponent("http://localhost:8000/v1/account/feed/callback")}&response_type=code&scope=read+write`;
  await page.goto(consent); await settle(page, 1500);
  await checkPage(page, "feed-consent");
  await page.goto(`${FEED}/@${USERNAME}`); await settle(page, 3500);
  await checkPage(page, "feed-profile");
  await page.goto(`${FEED}/settings/preferences/appearance`); await settle(page, 1500);
  await checkPage(page, "feed-preferences");
  await page.goto(`${FEED}/settings/profile`); await settle(page, 1500);
  await checkPage(page, "feed-settings-profile");
  await page.goto(`${FEED}/settings/preferences/notifications`); await settle(page, 1500);
  await checkPage(page, "feed-settings-notifications");
  await page.goto(`${FEED}/about`); await settle(page, 3500);
  await checkPage(page, "feed-about");
  await page.goto(`${FEED}/explore`); await settle(page, 3500);
  await checkPage(page, "feed-explore");
  await page.goto(`${FEED}/notifications`); await settle(page, 3500);
  await checkPage(page, "feed-notifications");
} finally {
  await browser.close();
}
const failed = results.filter((r) => !r.ok);
if (neutralSeen.size) console.log(`\nengine artwork URLs answered by the edge with Agora's neutral files (allowed):\n  ${[...neutralSeen].join("\n  ")}`);
console.log(`\n${results.length - failed.length}/${results.length} pages show no engine name (${LABEL}); screenshots in ${SHOTS}`);
process.exit(failed.length);
