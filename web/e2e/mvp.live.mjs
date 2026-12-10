// Live end-to-end walk of the Agora MVP loop in a real browser (Playwright, Chromium) against the REAL API, Keycloak,
// chat engine and feed engine of the live-local harness. Run by scripts/live_web.sh (which starts everything and sets
// the env vars below); skipped (exit 0) without them. Not part of `npm test`.
//   AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_ZULIP_EDGE, AGORA_LIVE_MASTODON_EDGE,
//   AGORA_LIVE_WEB_PASSWORD, AGORA_LIVE_WEB_SHOTS (screenshot folder)
// Against a real deployment (infra/deploy/test-server) leave both *_EDGE unset and set AGORA_LIVE_CHAT_HOST /
// AGORA_LIVE_SOCIAL_HOST to the engines' public names (chat.<domain>, social.<domain>): no request rewriting then.
// Two Keycloak members (weblive-ada, weblive-bea) sign in, onboard, see each other in matching, connect (Bea sends,
// Ada accepts), open the intro chat, Ada creates a group with Bea, both connect their feed (OAuth consent on the feed
// engine), Ada posts, and notifications are checked. Each step is reported PASS/FAIL; the exit code is the number of
// failed steps. Screenshots (deviceScaleFactor 2) are checked for the engine names.
import { createRequire } from "node:module";
import { mkdirSync, readdirSync, rmSync } from "node:fs";

const require = createRequire(import.meta.url);
const env = process.env;
const WEB = env.AGORA_LIVE_WEB_URL;
const API = env.AGORA_LIVE_API_URL;
const KC = env.AGORA_LIVE_KEYCLOAK_URL;
const ZEDGE = env.AGORA_LIVE_ZULIP_EDGE;
const MEDGE = env.AGORA_LIVE_MASTODON_EDGE;
const PASSWORD = env.AGORA_LIVE_WEB_PASSWORD;
const DEPLOYED = !ZEDGE && !MEDGE;
const CHAT_HOST = env.AGORA_LIVE_CHAT_HOST || "chat.localhost";
const SOCIAL_HOST = env.AGORA_LIVE_SOCIAL_HOST || "social.localhost";
const SHOTS = env.AGORA_LIVE_WEB_SHOTS || "/tmp/agora-web-live";
if (!(WEB && API && KC && PASSWORD && (DEPLOYED ? env.AGORA_LIVE_CHAT_HOST : ZEDGE && MEDGE))) {
  console.log("SKIP: needs the live-local harness (scripts/live_web.sh)");
  process.exit(0);
}
const { chromium } = require("playwright");
mkdirSync(SHOTS, { recursive: true });
for (const f of readdirSync(SHOTS)) if (/^fail-.*\.png$/.test(f)) rmSync(`${SHOTS}/${f}`);  // from earlier runs

const results = [];
const members = [];
const forbidden = /zulip|mastodon/i;
const RUN = Date.now().toString(36).slice(-5);

async function step(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`PASS ${name} (${Date.now() - t0} ms)`);
    return true;
  } catch (e) {
    results.push({ name, ok: false, why: String(e?.message ?? e).split("\n")[0] });
    console.log(`FAIL ${name}: ${String(e?.stack ?? e).split("\n").slice(0, 4).join(" | ")}`);
    for (const m of members) {
      const f = `${SHOTS}/fail-${results.length}-${m.username}.png`;
      await m.page.screenshot({ path: f }).catch(() => undefined);
      console.log(`  [${m.username}] at ${m.page.url()} (${f})`);
    }
    return false;
  }
}

function check(cond, msg) {
  if (!cond) throw new Error(msg);
}

/** The engines' public https names (the realm's redirect URIs) are served by the harness edges on plain http. */
async function mapEngines(context) {
  const map = [
    [/^https?:\/\/chat\.localhost(?=\/|$)/, ZEDGE],
    [/^https?:\/\/social\.localhost(?=\/|$)/, MEDGE],
    [/^https:\/\/localhost(?=\/|$)/, MEDGE], // the feed engine's LOCAL_DOMAIN
    // Keycloak is reached directly, but its redirects back to the engines' public names must go through a route too
    // (Chromium does not route the target of a network redirect), so it is proxied the same way.
    [new RegExp(`^${KC.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")}(?=/|$)`), KC],
  ];
  for (const [re, edge] of map) {
    await context.route(re, async (route) => {
      const req = route.request();
      const url = req.url().replace(re, edge);
      const hdrs = { ...req.headers() };
      if (edge === ZEDGE) {
        // The chat edge tells the engine the request came over plain http (X-Forwarded-Proto http), so its CSRF
        // origin check expects http://chat.localhost; the browser says https (harness artefact, not production).
        for (const k of ["origin", "referer"]) if (hdrs[k]) hdrs[k] = hdrs[k].replace(/^https:\/\/chat\.localhost/, "http://chat.localhost");
      }
      if (edge === MEDGE) {
        // The feed edge sends Host: localhost (its LOCAL_DOMAIN), so its CSRF origin check expects https://localhost.
        for (const k of ["origin", "referer"]) if (hdrs[k]) hdrs[k] = hdrs[k].replace(/^https:\/\/social\.localhost/, "https://localhost");
      }
      let resp;
      try {
        resp = await route.fetch({ url, maxRedirects: 0, headers: hdrs, timeout: 60000 });
      } catch {
        await route.abort().catch(() => undefined);  // e.g. the chat app's long-poll when its tab closes
        return;
      }
      const headers = { ...resp.headers() };
      const loc = headers.location;
      if (resp.status() >= 300 && resp.status() < 400 && loc) {
        // Chromium does not send the target of a fulfilled redirect through the route again, so the redirect is
        // replayed as a page that navigates (cookies set by the response are kept).
        // The feed engine's LOCAL_DOMAIN is "localhost" in the harness but its OIDC callback is on social.localhost
        // (in production both are social.<domain>): keep the browser on one name so its session cookie survives the
        // round trip to Keycloak (else omniauth fails with "Invalid 'state' parameter").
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

const shotsTaken = [];
async function shot(page, name, { checkText = true } = {}) {
  await page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => undefined);
  const path = `${SHOTS}/${name}.png`;
  await page.screenshot({ path, fullPage: false });
  shotsTaken.push(path);
  if (checkText) {
    const text = await page.evaluate(() => document.body.innerText);
    const title = await page.title();
    check(!forbidden.test(text) && !forbidden.test(title), `screen ${name} shows an engine name`);
  }
}

async function apiAs(page, method, path, body) {
  return page.evaluate(async ({ api, method, path, body }) => {
    const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
    const r = await fetch(`${api}/v1${path}`, { method, headers: { Authorization: `Bearer ${s?.accessToken}`,
      "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { api: API, method, path, body });
}

async function member(browser, username) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 });
  if (!DEPLOYED) await mapEngines(context);
  const page = await context.newPage();
  page.on("pageerror", (e) => console.log(`  [${username}] page error: ${e.message}`));
  page.on("response", (r) => {
    if (r.url().startsWith(API) && r.status() >= 400 && r.request().method() !== "OPTIONS")
      console.log(`  [${username}] API ${r.status()} ${r.request().method()} ${r.url().slice(API.length)}`);
  });
  const m = { context, page, username };
  members.push(m);
  return m;
}

async function keycloakLogin(page, username) {
  await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await page.fill("#username", username);
  await page.fill("#password", PASSWORD);
  await page.click("#kc-login");
}

async function signIn(m, shotName) {
  const { page } = m;
  await page.goto(`${WEB}/signin`);
  if (shotName) await shot(page, shotName);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await keycloakLogin(page, m.username);
  await page.getByText("One quick check").waitFor({ timeout: 20000 });
  await page.waitForLoadState("networkidle");  // hydrated, so the checkbox drives React state
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.waitForURL(/\/onboarding|\/home/, { timeout: 20000 });
}

async function addList(page, label, values) {
  for (const v of values) {
    await page.getByLabel(label, { exact: true }).fill(v);
    await page.getByLabel(label, { exact: true }).press("Enter");
  }
}

async function onboard(m, p, shotPrefix) {
  // Three chapters (About you / What you are looking for / Privacy and papers), each saved on "Save and continue".
  const { page } = m;
  await page.waitForURL(/\/onboarding/, { timeout: 20000 });
  const next = () => page.getByRole("button", { name: /^(Save and continue|Finish)$/ }).click();
  const title = (t) => page.getByRole("heading", { level: 1, name: t }).waitFor({ timeout: 15000 });
  await title("About you");
  await page.getByLabel("Display name").fill(p.name);
  await page.getByLabel("Short bio").fill(p.bio);
  await addList(page, "Fields", p.fields);
  await addList(page, "Methods", p.methods);
  await addList(page, "Topics", p.topics);
  await page.locator("#career").selectOption(p.career);
  if (shotPrefix) await shot(page, `${shotPrefix}-onboarding-basics`);
  await next(); await title("What you are looking for");
  await page.getByLabel("collaborator").check();
  await addList(page, "Questions you are stuck on", p.questions);
  await page.getByLabel("When can you collaborate?").fill("Tuesdays and Thursdays");
  await next(); await title("Privacy and papers");
  if (shotPrefix) await shot(page, `${shotPrefix}-onboarding-import`);
  await next();
  await page.waitForURL(/\/discover/, { timeout: 20000 });
}

const ADA = { name: `Ada Lovelace ${RUN}`, bio: "Computational ecologist modelling soil fungal networks.",
  fields: ["Ecology"], methods: ["Bayesian inference", "Network analysis"], topics: ["soil fungi", "mycorrhizal networks"],
  career: "postdoc", questions: ["How do fungal networks respond to drought?"] };
const BEA = { name: `Bea Okafor ${RUN}`, bio: "Applied mathematician working on network models of transport.",
  fields: ["Applied mathematics"], methods: ["Network analysis", "Bayesian inference"], topics: ["mycorrhizal networks", "graph theory"],
  career: "faculty", questions: ["Which network measures predict resilience?"] };

const browser = await chromium.launch();
// Usernames are overridable so a deployment can use fresh members per run (infra/deploy/test-server/e2e.sh).
const ada = await member(browser, env.AGORA_LIVE_ADA || "weblive-ada");
const bea = await member(browser, env.AGORA_LIVE_BEA || "weblive-bea");
const state = {};

await step("ada: sign in through Keycloak (OIDC + PKCE) and do the age check", () => signIn(ada, "01-signin"));
await step("ada: onboarding (profile) saved through the API", () => onboard(ada, ADA, "02"));
await step("bea: sign in through Keycloak and do the age check", () => signIn(bea));
await step("bea: onboarding (profile)", () => onboard(bea, BEA));

await step("bea: matching suggests Ada on Discover", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/discover`);
  await page.getByRole("heading", { name: "Suggestions" }).waitFor();
  const card = page.locator("article", { has: page.getByRole("link", { name: ADA.name }) });
  await card.waitFor({ timeout: 20000 });
  state.adaCard = true;
  await shot(page, "03-discover-suggestions");
});

await step("bea: send a connect request (human-only) from Discover", async () => {
  const { page } = bea;
  const card = page.locator("article", { has: page.getByRole("link", { name: ADA.name }) });
  await card.getByRole("button", { name: "Connect" }).click();
  await card.getByLabel("Short note").fill("Your fungal networks look like my transport graphs. Talk?");
  await card.getByRole("button", { name: "Send request" }).click();
  await page.getByText(`Request sent to ${ADA.name}.`).waitFor({ timeout: 15000 });
});

await step("ada: accept the request on Requests", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/requests`);
  const card = page.locator("article", { has: page.getByRole("link", { name: BEA.name }) });
  await card.waitFor({ timeout: 15000 });
  await shot(page, "04-requests-incoming");
  await card.getByRole("button", { name: "Accept" }).click();
  await card.getByText(/Accepted/i).first().waitFor({ timeout: 20000 });
  await shot(page, "05-request-accepted");
});

await step("ada: the chat link for Bea opens the real direct-message conversation", async () => {
  state.adaId = (await apiAs(ada.page, "GET", "/account/me")).body?.user_id;
  const { page } = ada;
  await page.goto(`${WEB}/chats`);
  const row = page.locator("article", { has: page.getByRole("link", { name: BEA.name }) });
  await row.waitFor({ timeout: 15000 });
  await shot(page, "06-chats");
  const href = await row.getByRole("link", { name: /Message/ }).getAttribute("href");
  console.log(`  DM link: ${href}`);
  check(href && /#narrow\/dm\/\d/.test(href), `DM link falls back to the inbox: ${href}`);
  state.dmHref = href;
});

/** Open a chat deep link in a new tab; signs in to the chat app through Keycloak (SSO) the first time. */
async function openChat(m, href) {
  const tab = await m.context.newPage();
  await tab.goto(href, { waitUntil: "domcontentloaded" });
  await tab.waitForLoadState("load").catch(() => undefined);
  // the harness replays the engine's redirect to its login page as a meta refresh, so wait for it to land
  await tab.waitForURL((u) => /\/login\//.test(u.pathname), { timeout: 8000 }).catch(() => undefined);
  if (/\/login\//.test(tab.url())) {
    await tab.locator("form[action^='/accounts/login/social/oidc'] button").first().click();
    await tab.waitForURL((u) => u.href.startsWith(KC) || (u.host === CHAT_HOST && !/^\/(login|complete|accounts)\//.test(u.pathname)),
      { timeout: 30000 });
    if (tab.url().startsWith(KC)) {
      if (await tab.locator("#username").count()) {
        await tab.fill("#username", m.username); await tab.fill("#password", PASSWORD); await tab.click("#kc-login");
      }
      await tab.waitForURL((u) => u.host === CHAT_HOST && !/^\/(login|complete|accounts)\//.test(u.pathname), { timeout: 30000 });
    }
    await tab.waitForLoadState("load").catch(() => undefined);
    const cont = tab.getByRole("button", { name: "Continue" });
    if (await cont.count()) {  // the chat engine's one-time "continue as <e-mail>" confirmation
      console.log(`  [${m.username}] chat engine first-login page at ${new URL(tab.url()).pathname}`);
      await tab.screenshot({ path: `${SHOTS}/chat-first-login-${m.username}.png` });
      const posted = tab.waitForResponse((r) => r.request().method() === "POST", { timeout: 30000 });
      await cont.click();
      const pr = await posted;
      console.log(`  [${m.username}] first-login POST ${pr.url()} -> ${pr.status()}`);
      if (pr.status() >= 400) console.log((await pr.text()).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").slice(0, 400));
      await tab.waitForLoadState("load").catch(() => undefined);
    }
    console.log(`  [${m.username}] signed in to the chat app through Keycloak; at ${new URL(tab.url()).pathname}`);
    await tab.goto(href, { waitUntil: "domcontentloaded" });
  }
  await tab.waitForLoadState("load").catch(() => undefined);
  await tab.waitForTimeout(3000); // the chat web app renders the narrow client-side
  return tab;
}

await step("ada: the DM link opens the intro conversation in the chat app (SSO)", async () => {
  check(state.dmHref, "no DM link");
  const tab = await openChat(ada, state.dmHref);
  const body = await tab.evaluate(() => document.body.innerText);
  console.log(`  chat tab at ${tab.url()}`);
  await tab.screenshot({ path: `${SHOTS}/07-chat-intro-dm.png` });
  shotsTaken.push(`${SHOTS}/07-chat-intro-dm.png`);
  check(/Welcome to your intro conversation on Agora/.test(body), "the intro message is not on screen");
  state.chatEngineNames = forbidden.test(body) ? body.match(forbidden)[0] : null;
  await tab.close();
});

await step("ada: create a group with Bea from Chats & groups", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/chats`);
  await page.getByRole("button", { name: "New group" }).click();
  state.groupName = `Fungal networks reading group ${RUN}`;
  await page.getByLabel("Group name", { exact: true }).fill(state.groupName);
  await page.getByLabel("What is it for?").fill("Papers on network models of mycorrhizal systems.");
  // scoped to the form: the chat list above also has a row labelled with Bea's name
  await page.getByRole("form", { name: "New group" }).getByLabel(BEA.name).check();
  await shot(page, "08-new-group");
  await page.getByRole("button", { name: "Create group" }).click();
  // the Groups list (the recent-chats list above can show the same group once it has messages)
  const groups = page.getByRole("region", { name: "Groups", exact: true });
  const row = groups.locator("article", { has: page.getByRole("link", { name: state.groupName, exact: true }) });
  await row.waitFor({ timeout: 20000 });
  const href = await row.getByRole("link", { name: /Open in chat/ }).getAttribute("href");
  console.log(`  group chat link: ${href}`);
  check(href && /#narrow\/channel\/\d+/.test(href), `group chat link is not the channel: ${href}`);
  state.groupHref = href;
  await row.getByRole("link", { name: state.groupName, exact: true }).click();
  await page.getByRole("heading", { name: "Members", exact: true }).waitFor();
  await page.getByRole("link", { name: BEA.name }).waitFor();
  await shot(page, "09-group");
});

await step("bea: the group shows up for Bea and its chat link opens the group channel", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/chats`);
  // In the Groups list: the recent-chats list above may name the group too (two links, strict-mode violation).
  await page.getByRole("region", { name: "Groups", exact: true }).getByRole("link", { name: state.groupName, exact: true }).waitFor({ timeout: 15000 });
  const tab = await openChat(bea, state.groupHref);
  const body = await tab.evaluate(() => document.body.innerText);
  console.log(`  chat tab at ${tab.url()}`);
  await tab.screenshot({ path: `${SHOTS}/10-chat-group-channel.png` });
  shotsTaken.push(`${SHOTS}/10-chat-group-channel.png`);
  check(body.includes(state.groupName), "the group channel is not on screen");
  await tab.close();
});

/** Settings > Connect your feed: the feed engine's OAuth consent (signing in to it through Keycloak first). */
async function connectFeed(m, shotPrefix) {
  const { page } = m;
  await page.goto(`${WEB}/settings`);
  await page.getByRole("heading", { name: "Connect your feed" }).waitFor();
  await page.getByText("Status: not connected yet.").waitFor({ timeout: 15000 });
  if (shotPrefix) await shot(page, `${shotPrefix}-settings-feed`);
  await page.getByRole("button", { name: "Connect your feed" }).click();
  const seen = [];
  for (let i = 0; i < 16 && !page.url().startsWith(`${WEB}/settings?feed=`); i++) {
    await page.waitForLoadState("load").catch(() => undefined);
    // a redirect replayed as a meta refresh (mapEngines) leaves the old URL in place for a moment: let it settle
    await page.waitForTimeout(1000);
    await page.waitForLoadState("load").catch(() => undefined);
    const u = new URL(page.url());
    const feedHost = u.host === SOCIAL_HOST || u.host === "localhost";  // LOCAL_DOMAIN redirects
    seen.push(`${u.host}${u.pathname}`);
    const authorize = page.getByRole("button", { name: /Authori[sz]e/ });
    if (feedHost && u.pathname === "/auth/sign_in") {
      await page.locator("a.button-openid_connect, form[action*='openid_connect'] button").first().click();
    } else if (page.url().startsWith(KC) && (await page.locator("#username").count())) {
      await page.fill("#username", m.username); await page.fill("#password", PASSWORD); await page.click("#kc-login");
    } else if (feedHost && u.pathname.startsWith("/oauth/authorize") && (await authorize.count())) {
      if (shotPrefix) {
        await page.screenshot({ path: `${SHOTS}/${shotPrefix}-feed-consent.png` });
        shotsTaken.push(`${SHOTS}/${shotPrefix}-feed-consent.png`);
        const t = await page.evaluate(() => document.body.innerText);
        state.consentEngineName = forbidden.test(t) ? t.match(forbidden)[0] : null;
      }
      await authorize.click();
    }
    await page.waitForURL((x) => `${x.host}${x.pathname}` !== `${u.host}${u.pathname}` || x.href.startsWith(`${WEB}/settings?feed=`),
      { timeout: 20000 }).catch(() => undefined);
  }
  console.log(`  [${m.username}] feed link path: ${seen.join(" -> ")}`);
  check(page.url().startsWith(`${WEB}/settings?feed=linked`), `did not come back linked: ${page.url()}`);
  await page.getByText("Your feed is connected.").waitFor({ timeout: 15000 });
  await page.getByText("Status: connected.").waitFor({ timeout: 15000 });
  if (shotPrefix) await shot(page, `${shotPrefix}-settings-feed-connected`);
}

await step("ada: Connect your feed (OAuth consent on the feed engine, through Keycloak)", () => connectFeed(ada, "11"));
await step("bea: Connect your feed", () => connectFeed(bea));

await step("ada: write a post on Home; it appears in her feed", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/home`);
  state.post = `New preprint: drought shifts mycorrhizal network hubs (${RUN})`;
  await page.getByLabel("Your post").fill(state.post);
  await page.getByRole("button", { name: "Post", exact: true }).click();
  await page.getByText("Posted to your feed.").waitFor({ timeout: 20000 });
  await page.getByText(state.post).first().waitFor({ timeout: 20000 });
  await shot(page, "13-home-feed-post");
});

await step("bea: follows Ada on the feed and sees her post on Home", async () => {
  const r = await apiAs(bea.page, "POST", `/requests/connections/${state.adaId}/follow`);
  check(r.status === 200, `follow: ${r.status} ${JSON.stringify(r.body)}`);
  const { page } = bea;
  for (let i = 0; i < 10; i++) {
    await page.goto(`${WEB}/home`);
    if (await page.getByText(state.post).first().waitFor({ timeout: 3000 }).then(() => true, () => false)) break;
  }
  await page.getByText(state.post).first().waitFor({ timeout: 5000 });
  await shot(page, "14-home-feed-bea");
});

await step("notifications: both members see the connection, Ada sees the request", async () => {
  for (const [m, name] of [[ada, "15-notifications-ada"], [bea, "16-notifications-bea"]]) {
    const { page } = m;
    await page.goto(`${WEB}/notifications`);
    await page.getByText("You are connected").first().waitFor({ timeout: 15000 });
    await shot(page, name);
  }
  const t = await ada.page.evaluate(() => document.body.innerText);
  check(/connect request|wants to connect/i.test(t), "Ada has no notification for the incoming request");
});

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} steps passed`);
for (const f of failed) console.log(`  failed: ${f.name}: ${f.why}`);
console.log(`screenshots: ${shotsTaken.length} in ${SHOTS}`);
// Agora's own screens are checked in shot() (a step fails if they name an engine). The engines' own pages are
// reported, not failed: their branding is open work (docs/DEFECTS.md LIVE-030, LIVE-031, LIVE-033).
console.log(`engine names on the engines' own pages: chat app ${state.chatEngineNames === undefined ? "not reached" : state.chatEngineNames ?? "none"}, feed consent ${state.consentEngineName === undefined ? "not shown (already authorized earlier)" : state.consentEngineName ?? "none"}`);
void state;
await browser.close();
process.exit(failed.length);
