// Launch-core live walk (docs/RELEASE.md: only the core loop is on). Three FRESH Keycloak members (infra/deploy/
// test-server/e2e.sh core) walk every launch-core flow in Chromium against the real API, Keycloak, chat and feed engines,
// at two viewports: phone 390x844 and desktop 1280x860. Actions are split between the two sizes (Bea connects and
// is accepted on desktop, Cy connects on the phone and is declined, one post is written at each size, ...), and every
// screen is opened, checked and screenshotted at BOTH sizes (core-<screen>-<phone|desktop>.png).
//
// UI gates checked on each screen (Kimi): nothing wider than 390 px on the phone, meaningful content within 80 px of
// the top at 390x844, primary actions at least 44x44 on the phone, no spinner left after load, no engine names (chat /
// feed engine) and no stated age on any member screen. Also: visible keyboard focus on key controls, and a network
// error shown with a working retry. Console errors, page errors and failed requests are recorded per screen.
// The exit code is the number of failed steps. Env: as mvp.live.mjs (AGORA_LIVE_*; AGORA_LIVE_CY for the third member).
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const env = process.env;
const [WEB, API, KC, PASSWORD] = [env.AGORA_LIVE_WEB_URL, env.AGORA_LIVE_API_URL, env.AGORA_LIVE_KEYCLOAK_URL, env.AGORA_LIVE_WEB_PASSWORD];
const USERS = [env.AGORA_LIVE_ADA, env.AGORA_LIVE_BEA, env.AGORA_LIVE_CY];
const SHOTS = env.AGORA_LIVE_WEB_SHOTS || "/tmp/agora-core";
if (!(WEB && API && KC && PASSWORD && USERS.every(Boolean))) {
  console.log("SKIP: needs a deployment and three fresh members (infra/deploy/test-server/e2e.sh core)");
  process.exit(0);
}
const { chromium } = require("playwright");
mkdirSync(SHOTS, { recursive: true });
const RUN = Date.now().toString(36).slice(-5);
const PHONE = { width: 390, height: 844 };
const DESK = { width: 1280, height: 860 };
const ENGINE = /zulip|mastodon/i;
const AGE = /\b(13|16|18|21)\s*\+|\b(13|16|18|21) (years|or older)|adults? only|over (13|18)\b/i;
const results = [];
const table = {};  // flow -> { phone, desktop }
const errorsByScreen = {};
let current = "start";

const check = (c, m) => { if (!c) throw new Error(m); };
async function step(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`PASS ${name} (${Date.now() - t0} ms)`);
    return true;
  } catch (e) {
    results.push({ name, ok: false, why: String(e?.message ?? e).split("\n")[0] });
    console.log(`FAIL ${name}: ${String(e?.message ?? e).split("\n").slice(0, 3).join(" | ")}`);
    for (const m of members) await m.page.screenshot({ path: `${SHOTS}/core-FAIL-${results.length}-${m.key}.png` }).catch(() => undefined);
    return false;
  }
}
/** A flow at one viewport: recorded in the PASS/FAIL table. */
async function flow(name, vw, fn) {
  const ok = await step(`${name} [${vw}]`, fn);
  (table[name] ??= {})[vw] = ok ? "PASS" : "FAIL";
}

const members = [];
async function member(browser, key, username) {
  const context = await browser.newContext({ viewport: DESK, deviceScaleFactor: 1 });
  const page = await context.newPage();
  const note = (kind, text) => ((errorsByScreen[current] ??= []).push(`[${key}] ${kind} ${text}`.slice(0, 300)));
  page.on("pageerror", (e) => note("pageerror", e.message));
  page.on("console", (msg) => { if (msg.type() === "error") note("console", msg.text()); });
  page.on("requestfailed", (r) => { if (!/aborted/i.test(r.failure()?.errorText ?? "")) note("requestfailed", `${r.method()} ${r.url()} ${r.failure()?.errorText}`); });
  page.on("response", (r) => {
    if (r.url().startsWith(API) && r.status() >= 400 && r.request().method() !== "OPTIONS") note("api", `${r.status()} ${r.request().method()} ${r.url().slice(API.length)}`);
  });
  const m = { key, username, context, page };
  members.push(m);
  return m;
}

async function apiAs(page, method, path, body) {
  return page.evaluate(async ({ api, method, path, body }) => {
    const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
    const r = await fetch(`${api}/v1${path}`, { method, headers: { Authorization: `Bearer ${s?.accessToken}`, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { api: API, method, path, body });
}

async function setSize(m, vw) {
  await m.page.setViewportSize(vw === "phone" ? PHONE : DESK);
}

const gateTable = {};  // screen -> { phone, desktop }: "ok" or the problems found
/** Checks a screen against the UI gates at the page's current size and screenshots it. A gate problem is recorded as
 * its own failed step ("UI gates: <screen> [<size>]") and does not stop the flow that is being walked. */
async function gates(m, screenName, vw) {
  const { page } = m;
  current = screenName;
  const bad = [];
  const want = (c, msg) => { if (!c) bad.push(msg); };
  await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => undefined);
  // no indefinite spinner: whatever says "Loading" must be gone within 10 s
  const spin = page.locator("[aria-busy=true], :text-matches('^(Loading|Searching)…$')");
  await spin.first().waitFor({ state: "hidden", timeout: 10000 }).catch(() => undefined);
  want((await spin.filter({ visible: true }).count()) === 0, "still loading after 10 s");
  const text = await page.evaluate(() => document.body.innerText);
  want(!ENGINE.test(text) && !ENGINE.test(await page.title()), `names an engine (${text.match(ENGINE)?.[0]})`);
  want(!AGE.test(text), `states an age ("${text.match(AGE)?.[0]}")`);
  if (vw === "phone") {
    const g = await page.evaluate(() => {
      if (!location.hash) window.scrollTo(0, 0);  // a #section link is measured where it lands
      const W = window.innerWidth;
      const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
        return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && !e.closest(".sr-only,[hidden],[aria-hidden=true]"); };
      const clipped = [...document.querySelectorAll("main *, header *, nav.bottom-nav *")].filter((e) => {
        if (!vis(e) || e.closest("[data-scroll-x], .tabs, pre, code, table")) return false;
        const r = e.getBoundingClientRect();
        return r.right > W + 1 && r.left < W;
      }).slice(0, 4).map((e) => `${e.tagName.toLowerCase()}.${String(e.className).split(" ")[0]} "${(e.textContent || "").trim().slice(0, 30)}" right=${Math.round(e.getBoundingClientRect().right)}`);
      // the first visible element with text of its own (the skip link and screen-reader text excluded): a blank band
      // above the content fails, a top bar or page header counts as content
      const ownText = (e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 1);
      const first = [...document.body.querySelectorAll("*")].find((e) => vis(e) && ownText(e) && !e.closest(".skip-link, [class*=skip]")
        && e.getBoundingClientRect().bottom > 0);
      const small = [...document.querySelectorAll("main .btn-primary, nav.bottom-nav a, .mobile-bar .icon-btn")].filter(vis)
        .map((e) => ({ t: (e.getAttribute("aria-label") || e.textContent || "").trim().slice(0, 30), r: e.getBoundingClientRect() }))
        .filter((x) => x.r.width < 44 || x.r.height < 44).slice(0, 4).map((x) => `"${x.t}" ${Math.round(x.r.width)}x${Math.round(x.r.height)}`);
      return { scrollW: document.documentElement.scrollWidth, clipped, top: first ? Math.round(first.getBoundingClientRect().top) : null,
        firstText: first ? (first.textContent || "").trim().slice(0, 30) : null, small };
    });
    want(g.scrollW <= 391, `page is ${g.scrollW}px wide on a 390px phone`);
    want(g.clipped.length === 0, `cut off at the right edge: ${g.clipped.join("; ")}`);
    want(g.top !== null && g.top <= 80, `first content "${g.firstText}" starts at ${g.top}px`);
    want(g.small.length === 0, `primary targets under 44x44: ${g.small.join("; ")}`);
  }
  await page.screenshot({ path: `${SHOTS}/core-${screenName}-${vw}.png`, fullPage: true });
  (gateTable[screenName] ??= {})[vw] = bad.length ? bad.join("; ") : "ok";
  if (bad.length) {
    results.push({ name: `UI gates: ${screenName} [${vw}]`, ok: false, why: bad.join("; ") });
    console.log(`FAIL UI gates: ${screenName} [${vw}]: ${bad.join("; ")}`);
  }
}

/** Open a screen and check it at both sizes (phone first, then desktop; the page is left at desktop size). */
async function both(m, flowName, path, screenName, ready) {
  for (const vw of ["phone", "desktop"]) {
    await flow(flowName, vw, async () => {
      await setSize(m, vw);
      if (path) await m.page.goto(`${WEB}${path}`);
      if (ready) await ready(m.page, vw);
      await gates(m, screenName, vw);
    });
  }
  await setSize(m, "desktop");
}

async function signIn(m) {
  const { page } = m;
  current = "signin";
  await page.goto(`${WEB}/signin`);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await page.fill("#username", m.username);
  await page.fill("#password", PASSWORD);
  await page.click("#kc-login");
  await page.getByText("One quick check").waitFor({ timeout: 30000 });
  await page.waitForLoadState("networkidle");
  const t = await page.evaluate(() => document.body.innerText);
  check(!AGE.test(t), `the age check states an age: ${t.match(AGE)?.[0]}`);
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.waitForURL(/\/onboarding/, { timeout: 20000 });
  m.id = (await apiAs(page, "GET", "/account/me")).body?.user_id;
}

async function addList(page, label, values) {
  for (const v of values) { await page.getByLabel(label, { exact: true }).fill(v); await page.getByLabel(label, { exact: true }).press("Enter"); }
}
/** The three onboarding chapters through the UI; screenshots of each at the member's current size. */
async function onboard(m, p, vw) {
  const { page } = m;
  const next = () => page.getByRole("button", { name: /^(Save and continue|Finish)$/ }).click();
  const title = (t) => page.getByRole("heading", { level: 1, name: t }).waitFor({ timeout: 15000 });
  await title("About you");
  await page.getByLabel("Display name").waitFor({ timeout: 15000 });  // the form, not the "…" while it loads
  await gates(m, "onboarding-1", vw);
  await page.getByLabel("Display name").fill(p.name);
  await page.getByLabel("Short bio").fill(p.bio);
  await addList(page, "Fields", p.fields);
  await addList(page, "Methods", p.methods);
  await addList(page, "Topics", p.topics);
  await page.locator("#career").selectOption(p.career);
  await next(); await title("What you are looking for");
  await gates(m, "onboarding-2", vw);
  await page.getByLabel("collaborator").check();
  await addList(page, "Questions you are stuck on", p.questions);
  await next(); await title("Privacy and papers");
  if (p.methodsPublic) await page.locator("#vis-methods").selectOption("public");  // so "why you match" may name them
  await gates(m, "onboarding-3", vw);
  await next();
  await page.waitForURL(/\/discover/, { timeout: 20000 });
}

const P = {
  ada: { name: `Ada Lovelace ${RUN}`, bio: `Computational ecologist modelling soil fungal networks ${RUN}.`, fields: ["Ecology"], methods: ["Bayesian inference", "Network analysis"],
    topics: ["soil fungi", "mycorrhizal networks"], career: "postdoc", questions: ["How do fungal networks respond to drought?"], methodsPublic: true },
  bea: { name: `Bea Okafor ${RUN}`, bio: "Applied mathematician working on network models of transport.", fields: ["Applied mathematics"],
    methods: ["Network analysis", "Bayesian inference"], topics: ["mycorrhizal networks", "graph theory"], career: "faculty", questions: ["Which network measures predict resilience?"] },
  cy: { name: `Cy Tanaka ${RUN}`, bio: "Soil microbiologist studying drought recovery.", fields: ["Ecology"], methods: ["Bayesian inference"],
    topics: ["soil fungi", "drought"], career: "phd", questions: ["How fast do soil microbes recover after drought?"] },
};

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
const ada = await member(browser, "ada", USERS[0]);
const bea = await member(browser, "bea", USERS[1]);
const cy = await member(browser, "cy", USERS[2]);
const st = {};

// ---- Sign-in, onboarding (Ada and Cy on the phone, Bea on desktop) ----
await flow("sign-in and age check", "phone", async () => { await setSize(ada, "phone"); await signIn(ada); });
await flow("sign-in and age check", "desktop", () => signIn(bea));
await flow("onboarding", "phone", () => onboard(ada, P.ada, "phone"));
await flow("onboarding", "desktop", () => onboard(bea, P.bea, "desktop"));
await step("cy signs in and onboards (phone)", async () => { await setSize(cy, "phone"); await signIn(cy); await onboard(cy, P.cy, "phone"); });
for (const m of [ada, cy]) await setSize(m, "desktop");

// ---- Discover with "why you match" ----
await both(bea, "Discover with why-you-match", "/discover", "discover", async (page) => {
  const card = page.locator("article", { has: page.getByRole("link", { name: P.ada.name }) });
  await card.waitFor({ timeout: 20000 });
  const why = (await card.locator(".why").innerText()).trim();
  console.log(`  why Bea matches Ada: "${why}"`);
  // Ada shows her methods to everyone; both use Network analysis and Bayesian inference
  check(/network analysis|bayesian inference/i.test(why), `"why you match" does not name the shared methods Ada shows: "${why}"`);
});

// ---- Profiles: own, another member's, visibility ----
await step("ada sets her bio to Just me in Settings (profile visibility)", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/settings#privacy`);
  await page.locator("#set-vis-bio").selectOption("private");
  await page.getByRole("button", { name: "Save privacy" }).click();
  await page.getByText("Privacy saved.").waitFor({ timeout: 15000 });
});
await both(ada, "own profile", "/profile", "profile-own", async (page) => {
  await page.getByText(P.ada.bio).first().waitFor({ timeout: 15000 });
});
await both(bea, "another member's profile (visibility respected)", null, "profile-other", async (page) => {
  await page.goto(`${WEB}/profile/${ada.id}`);
  await page.getByRole("heading", { level: 1, name: P.ada.name }).waitFor({ timeout: 15000 });
  check(!(await page.evaluate(() => document.body.innerText)).includes(P.ada.bio), "Ada's bio is set to Just me but Bea sees it");
});

// ---- Connect requests with a note; accept (desktop) and decline (phone) ----
await flow("connect request with a note", "desktop", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/discover`);
  const card = page.locator("article", { has: page.getByRole("link", { name: P.ada.name }) });
  await card.getByRole("button", { name: "Connect" }).click();
  await card.getByLabel("Short note").fill("Your fungal networks look like my transport graphs. Talk?");
  await card.getByRole("button", { name: "Send request" }).click();
  await page.getByText(`Request sent to ${P.ada.name}.`).waitFor({ timeout: 15000 });
});
await flow("connect request with a note", "phone", async () => {
  const { page } = cy;
  await setSize(cy, "phone");
  await page.goto(`${WEB}/discover`);
  const card = page.locator("article", { has: page.getByRole("link", { name: P.ada.name }) });
  await card.waitFor({ timeout: 20000 });
  await card.getByRole("button", { name: "Connect" }).click();
  await card.getByLabel("Short note").fill("We both work on soil fungi and drought.");
  await card.getByRole("button", { name: "Send request" }).click();
  await page.getByText(`Request sent to ${P.ada.name}.`).waitFor({ timeout: 15000 });
  await setSize(cy, "desktop");
});
await both(ada, "requests inbox", "/requests", "requests", async (page) => {
  await page.locator("article", { has: page.getByRole("link", { name: P.bea.name }) }).waitFor({ timeout: 15000 });
});
await flow("accept / decline", "desktop", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/requests`);
  const card = page.locator("article", { has: page.getByRole("link", { name: P.bea.name }) });
  await card.getByText("Your fungal networks look like my transport graphs").waitFor();
  await card.getByRole("button", { name: "Accept" }).click();
  await card.getByText(/private chat with starter questions/).waitFor({ timeout: 20000 });
});
await flow("accept / decline", "phone", async () => {
  const { page } = ada;
  await setSize(ada, "phone");
  await page.goto(`${WEB}/requests`);
  const card = page.locator("article", { has: page.getByRole("link", { name: P.cy.name }) });
  await card.getByRole("button", { name: "Decline" }).click();
  await card.getByText("This request was declined.").waitFor({ timeout: 20000 });
  await setSize(ada, "desktop");
});

// ---- Connections list (Chats: people you can message) ----
await both(ada, "connections list", "/chats", "chats", async (page) => {
  const people = page.getByRole("region", { name: "People you can message" });
  await people.getByRole("link", { name: P.bea.name, exact: true }).waitFor({ timeout: 15000 });
  check((await people.getByRole("link", { name: P.cy.name, exact: true }).count()) === 0, "a declined request shows up as a connection");
  const href = await people.getByRole("link", { name: new RegExp(`Message ${P.bea.name}`) }).getAttribute("href");
  check(/#narrow\/dm\/\d/.test(href ?? ""), `DM link is not a conversation: ${href}`);
});

// ---- Create group, open its chat link, invite by link (no internal ids) ----
await flow("create group", "desktop", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/chats`);
  await page.getByRole("button", { name: "New group" }).click();
  st.group = `Fungal networks reading group ${RUN}`;
  const form = page.getByRole("form", { name: "New group" });
  await form.getByLabel("Group name", { exact: true }).fill(st.group);
  await form.getByLabel("What is it for?").fill("Papers on network models of mycorrhizal systems.");
  await form.getByLabel(P.bea.name).check();
  await form.getByRole("button", { name: "Create group" }).click();
  const row = page.getByRole("region", { name: "Groups", exact: true }).locator("article", { has: page.getByRole("link", { name: st.group, exact: true }) });
  await row.waitFor({ timeout: 20000 });
  st.groupHref = await row.getByRole("link", { name: /Open in chat/ }).getAttribute("href");
  check(/#narrow\/channel\/\d+/.test(st.groupHref ?? ""), `group chat link is not the channel: ${st.groupHref}`);
  await row.getByRole("link", { name: st.group, exact: true }).click();
  await page.waitForURL(/\/chats\/[^/]+$/);
  st.groupPath = new URL(page.url()).pathname;
});
await flow("create group", "phone", async () => {
  const { page } = bea;
  await setSize(bea, "phone");
  await page.goto(`${WEB}/chats`);
  await page.getByRole("button", { name: "New group" }).click();
  const form = page.getByRole("form", { name: "New group" });
  await form.getByLabel("Group name", { exact: true }).fill(`Transport graphs ${RUN}`);
  await form.getByRole("button", { name: "Create group" }).click();
  await page.getByRole("region", { name: "Groups", exact: true }).getByRole("link", { name: `Transport graphs ${RUN}`, exact: true }).waitFor({ timeout: 20000 });
  await setSize(bea, "desktop");
});
await both(ada, "group page and chat link", null, "group", async (page) => {
  await page.goto(`${WEB}${st.groupPath}`);
  await page.getByRole("heading", { name: "Members", exact: true }).waitFor({ timeout: 15000 });
  const open = await page.getByRole("link", { name: "Open in chat" }).first().getAttribute("href");
  check(open === st.groupHref, `group page chat link ${open} != ${st.groupHref}`);
});
await flow("invite by link", "desktop", async () => {
  const { page } = ada;
  await page.goto(`${WEB}${st.groupPath}`);
  await page.getByRole("form", { name: "Create an invite link" }).getByRole("button", { name: "Create link" }).click();
  await page.getByText(/Invite link created/).waitFor({ timeout: 15000 });
  st.invite = (await page.getByRole("list", { name: "Invite links" }).locator("code").first().innerText()).trim();
  check(/\/join\/[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(st.invite), `not a signed invite link: ${st.invite}`);
});
await flow("invite by link", "phone", async () => {
  const { page } = cy;
  await setSize(cy, "phone");
  await page.goto(st.invite);
  await page.getByRole("button", { name: `Join ${st.group}` }).click();
  await page.getByText(`You joined ${st.group}.`).waitFor({ timeout: 20000 });
  await gates(cy, "join-by-link", "phone");
  await setSize(cy, "desktop");
});
await step("bea's chat link for the group opens the group channel (chat app, SSO)", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/chats`);
  const link = page.getByRole("region", { name: "Groups", exact: true }).getByRole("link", { name: new RegExp(`Open in chat \\(${st.group}\\)`) });
  check((await link.getAttribute("href")) === st.groupHref, "Bea's link differs from Ada's");
  const tab = await bea.context.newPage();
  await tab.goto(st.groupHref, { waitUntil: "domcontentloaded" });
  await tab.waitForURL((u) => /\/login\//.test(u.pathname) || u.href.startsWith(KC), { timeout: 15000 }).catch(() => undefined);
  if (/\/login\//.test(tab.url())) await tab.locator("form[action^='/accounts/login/social/oidc'] button").first().click();
  if (tab.url().startsWith(KC) || (await tab.waitForURL((u) => u.href.startsWith(KC), { timeout: 8000 }).then(() => true, () => false))) {
    if (await tab.locator("#username").count()) { await tab.fill("#username", bea.username); await tab.fill("#password", PASSWORD); await tab.click("#kc-login"); }
  }
  await tab.waitForURL((u) => u.href.startsWith(st.groupHref.split("#")[0]) && !/\/(login|accounts|complete)\//.test(u.pathname), { timeout: 30000 });
  const cont = tab.getByRole("button", { name: "Continue" });
  if (await cont.count()) { await cont.click(); await tab.waitForLoadState("load"); await tab.goto(st.groupHref); }
  await tab.waitForTimeout(3000);
  check((await tab.evaluate(() => document.body.innerText)).includes(st.group), "the group channel is not on screen");
  await tab.close();
});

// ---- Home feed: connect the feed (real consent), post, reply, like, repost, bookmark; state survives a reload ----
async function linkFeed(m) {
  const { page } = m;
  await page.goto(`${WEB}/settings`);
  await page.getByText("Status: not connected yet.").waitFor({ timeout: 20000 });
  await page.getByRole("button", { name: "Connect your feed" }).click();
  for (let n = 0; n < 12 && !page.url().startsWith(`${WEB}/settings?feed=`); n++) {
    await page.waitForLoadState("load").catch(() => undefined);
    const u = new URL(page.url());
    const authorize = page.getByRole("button", { name: /Authori[sz]e/ });
    if (u.pathname === "/auth/sign_in") await page.locator("a.button-openid_connect, form[action*='openid_connect'] button").first().click();
    else if (page.url().startsWith(KC) && (await page.locator("#username").count())) {
      await page.fill("#username", m.username); await page.fill("#password", PASSWORD); await page.click("#kc-login");
    } else if (u.pathname.startsWith("/oauth/authorize") && (await authorize.count())) await authorize.click();
    await page.waitForURL((x) => x.href !== u.href, { timeout: 20000 }).catch(() => undefined);
  }
  check(page.url().startsWith(`${WEB}/settings?feed=linked`), `feed not linked: ${page.url()}`);
}
await step("ada and bea connect their feed (consent screen); bea follows ada", async () => {
  await linkFeed(ada);
  await linkFeed(bea);
  const r = await apiAs(bea.page, "POST", `/requests/connections/${ada.id}/follow`);
  check(r.status === 200, `follow: ${r.status}`);
});
const post = (vw) => `Drought shifts mycorrhizal hubs, ${vw} note ${RUN}`;
for (const vw of ["desktop", "phone"]) {
  await flow("Home: write a post", vw, async () => {
    const { page } = ada;
    await setSize(ada, vw);
    await page.goto(`${WEB}/home`);
    await page.getByLabel("Your post").fill(post(vw));
    await page.getByRole("button", { name: "Post", exact: true }).click();
    await page.getByText("Posted to your feed.").waitFor({ timeout: 20000 });
    await page.getByText(post(vw)).first().waitFor({ timeout: 20000 });
    await gates(ada, "home", vw);
  });
}
await setSize(ada, "desktop");
const cardOf = (page, text) => page.locator("article.post").filter({ hasText: text }).first();
async function seePost(page, text) {
  for (let i = 0; i < 10; i++) {
    await page.goto(`${WEB}/home`);
    if (await cardOf(page, text).waitFor({ timeout: 3000 }).then(() => true, () => false)) return cardOf(page, text);
  }
  throw new Error(`post not on Home: ${text}`);
}
for (const vw of ["desktop", "phone"]) {
  await flow("Home: like, repost, save survive a reload", vw, async () => {
    const { page } = bea;
    await setSize(bea, vw);
    const card = await seePost(page, post(vw));
    for (const b of ["Like", "Repost", "Save"]) {
      await card.getByRole("button", { name: new RegExp(`^.?${b}`) }).click();
      await card.getByRole("button", { name: new RegExp(`^.?${b === "Save" ? "Saved" : `${b}d|${b}ed`}`) }).waitFor({ timeout: 15000 });
    }
    await page.reload();
    const again = cardOf(page, post(vw));
    await again.waitFor({ timeout: 20000 });
    for (const b of ["Liked", "Reposted", "Saved"]) {
      check((await again.getByRole("button", { name: new RegExp(`^.?${b}`) }).getAttribute("aria-pressed")) === "true", `${b} did not survive the reload`);
    }
    await page.getByRole("tab", { name: "Saved" }).click();
    await cardOf(page, post(vw)).waitFor({ timeout: 15000 });
  });
  await flow("Home: reply", vw, async () => {
    const { page } = bea;
    const card = await seePost(page, post(vw));
    await card.getByRole("button", { name: /^.?Reply/ }).click();
    await card.getByLabel("Your reply").fill(`Which sites, ${vw}? ${RUN}`);
    await card.getByRole("button", { name: /^Reply$|^Post reply$|^Send$/ }).last().click();
    await page.getByText("Reply posted.").waitFor({ timeout: 20000 });
    await gates(bea, "home-after-actions", vw);
  });
}
await setSize(bea, "desktop");

// ---- Report a post ----
await flow("report a post", "desktop", async () => {
  const { page } = bea;
  const card = await seePost(page, post("phone"));
  await card.getByRole("button", { name: new RegExp(`Report this post by ${P.ada.name}`) }).click();
  await card.getByLabel("Reason").selectOption("spam");
  await card.getByRole("button", { name: "Send report" }).click();
  await card.getByText(/moderators will review this post/).waitFor({ timeout: 15000 });
});

// ---- Search: people, groups, posts ----
for (const [type, q, expect] of [["people", P.ada.name, P.ada.name], ["groups", st.group ?? `reading group ${RUN}`, st.group], ["posts", `mycorrhizal hubs ${RUN}`, "Drought shifts"]]) {
  await both(bea, `search ${type}`, `/search?q=${encodeURIComponent(q)}&type=${type}`, `search-${type}`, async (page) => {
    await page.getByRole("tabpanel").getByText(expect ?? "(missing)").first().waitFor({ timeout: 20000 });
  });
}

// ---- Notifications: unread state, mark one read (phone), mark all read (desktop) ----
await flow("notifications: unread, mark read", "phone", async () => {
  const { page } = ada;
  await setSize(ada, "phone");
  await page.goto(`${WEB}/notifications`);
  const unread = page.locator("li.card.unread");
  await unread.first().waitFor({ timeout: 15000 });
  const before = await unread.count();
  await gates(ada, "notifications", "phone");
  await unread.first().getByRole("button", { name: /^Mark read/ }).click();
  await page.waitForFunction((n) => document.querySelectorAll("li.card.unread").length === n - 1, before, { timeout: 15000 });
  await setSize(ada, "desktop");
});
await flow("notifications: unread, mark read", "desktop", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/notifications`);
  await gates(ada, "notifications", "desktop");
  await page.getByRole("button", { name: "Mark all read" }).click();
  await page.waitForFunction(() => document.querySelectorAll("li.card.unread").length === 0, null, { timeout: 15000 });
  await page.reload();
  await page.locator("li.card").first().waitFor({ timeout: 15000 });
  check((await page.locator("li.card.unread").count()) === 0, "unread again after a reload");
});

// ---- Settings: notification preferences survive a reload; account security page ----
await both(ada, "settings and notification prefs", "/settings", "settings", async (page, vw) => {
  const box = page.locator("#notifications fieldset").first().getByRole("checkbox").first();
  await box.waitFor({ timeout: 15000 });
  const was = await box.isChecked();
  await box.setChecked(!was);
  await page.getByRole("button", { name: "Save notifications" }).click();
  await page.getByText("Notification settings saved.").waitFor({ timeout: 15000 });
  await page.reload();
  const now = page.locator("#notifications fieldset").first().getByRole("checkbox").first();
  await now.waitFor({ timeout: 15000 });
  check((await now.isChecked()) === !was, `notification preference did not survive the reload (${vw})`);
});
await both(ada, "account security (sessions)", "/settings#security", "security", async (page) => {
  const sec = page.locator("#security");
  await sec.getByRole("heading", { name: "Signed-in devices" }).waitFor({ timeout: 20000 });
  await sec.getByText("This device").or(sec.getByText("No other signed-in devices.")).first().waitFor({ timeout: 15000 });
});

// ---- Block a member: gone from Discover and search, both ways ----
await flow("block a member (gone from Discover and search)", "desktop", async () => {
  const { page } = ada;
  const seen = await apiAs(page, "GET", `/search?q=${encodeURIComponent(P.cy.name)}&type=people`);
  st.cyFoundBefore = JSON.stringify(seen.body ?? "").includes(cy.id);
  console.log(`  before the block: Cy in Ada's people search: ${st.cyFoundBefore}`);
  await page.goto(`${WEB}/profile/${cy.id}`);
  await page.getByRole("heading", { level: 1, name: P.cy.name }).waitFor({ timeout: 15000 });
  await page.getByRole("button", { name: "Block", exact: true }).click();
  await page.getByRole("button", { name: `Block ${P.cy.name}` }).click();
  await page.getByText(`${P.cy.name} is blocked.`).waitFor({ timeout: 15000 });
  for (const [who, other, name] of [[ada, cy, P.cy.name], [cy, ada, P.ada.name]]) {
    await who.page.goto(`${WEB}/discover`);
    await who.page.getByRole("heading", { name: "Suggestions" }).waitFor();
    await who.page.waitForLoadState("networkidle").catch(() => undefined);
    check((await who.page.getByRole("link", { name }).count()) === 0, `${who.key} still sees ${name} on Discover after the block`);
    await who.page.goto(`${WEB}/search?q=${encodeURIComponent(name)}&type=people`);
    await who.page.waitForLoadState("networkidle").catch(() => undefined);
    await who.page.getByRole("tabpanel").locator(":scope >> text=/Searching…/").waitFor({ state: "detached", timeout: 15000 }).catch(() => undefined);
    check((await who.page.getByRole("tabpanel").getByRole("link", { name }).count()) === 0, `${who.key} still finds ${name} in search after the block`);
    const r = await apiAs(who.page, "GET", `/profile/${other.id}`);
    console.log(`  ${who.key} opening the blocked member's profile through the API: ${r.status}`);
  }
});

// ---- Help and support: open a ticket, see it in Settings ----
await both(bea, "help centre", "/help", "help", async (page) => {
  await page.getByRole("heading", { level: 1, name: "How can we help?" }).waitFor({ timeout: 15000 });
  await page.getByRole("link", { name: "Getting started" }).waitFor({ timeout: 15000 });
  await page.waitForLoadState("networkidle").catch(() => undefined);
  const t = await page.evaluate(() => document.body.innerText);
  const off = t.match(/Connect your AI|Idea Vault|Vault recovery|Secure messages|AI agents in groups/);
  check(!off, `the help centre describes a switched-off feature: "${off?.[0]}"`);
});
await flow("support: open a ticket", "desktop", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/contact`);
  const form = page.getByRole("form", { name: "Contact support" });
  await form.waitFor({ timeout: 15000 });
  await form.locator("#ct-cat").selectOption({ index: 1 });
  await form.getByLabel("Subject").fill(`Cannot find my group ${RUN}`);
  await form.getByLabel("What happened?").fill("I made a group but cannot find where to invite people.");
  await form.getByRole("button", { name: "Send" }).click();
  await page.getByText(/We've got your message/).waitFor({ timeout: 15000 });
  await page.goto(`${WEB}/settings#support-h`);
  await page.getByRole("button", { name: `Cannot find my group ${RUN}` }).waitFor({ timeout: 15000 });
});
await both(bea, "support: open a ticket", "/contact", "contact", async (page) => {
  await page.getByRole("form", { name: "Contact support" }).waitFor({ timeout: 15000 });
});

// ---- A network error is shown with a retry that works; keyboard focus is visible ----
for (const [path, api, ready] of [["/notifications", "/v1/notifications", "li.card"], ["/discover", "/v1/matching/suggestions", "article"]]) {
  await step(`network error on ${path} is shown with a working retry`, async () => {
    const { page } = bea;
    current = `neterror${path}`;
    const re = new RegExp(`^${API.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")}${api}(\\?|$)`);
    await page.route(re, (r) => r.abort("internetdisconnected"));
    await page.goto(`${WEB}${path}`);
    const alert = page.getByRole("alert").filter({ hasText: /reach Agora|connection/i }).first();
    await alert.waitFor({ timeout: 15000 });
    await page.screenshot({ path: `${SHOTS}/core-neterror${path.replace("/", "-")}-desktop.png` });
    await page.unroute(re);
    await page.getByRole("button", { name: "Try again" }).first().click();
    await alert.waitFor({ state: "detached", timeout: 20000 }).catch(() => undefined);
    check((await alert.count()) === 0, "the error stays after a successful retry");
    await page.locator(ready).first().or(page.locator(".empty")).first().waitFor({ timeout: 20000 });
  });
}
await step("keyboard focus is visible on key controls (desktop)", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/discover`);
  await page.locator("article").first().waitFor({ timeout: 15000 });
  const seen = [];
  for (let i = 0; i < 25 && seen.length < 6; i++) {
    await page.keyboard.press("Tab");
    const f = await page.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body) return null;
      const s = getComputedStyle(e);
      const ring = (s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0) || (s.boxShadow && s.boxShadow !== "none");
      return { what: `${e.tagName.toLowerCase()} "${(e.getAttribute("aria-label") || e.textContent || "").trim().slice(0, 24)}"`, ring };
    });
    if (f) seen.push(f);
  }
  console.log(`  focused: ${seen.map((f) => `${f.what}${f.ring ? "" : " (NO RING)"}`).join(", ")}`);
  check(seen.length >= 3, "Tab reached fewer than 3 controls");
  check(seen.every((f) => f.ring), `no visible focus ring on: ${seen.filter((f) => !f.ring).map((f) => f.what).join(", ")}`);
});

// ---- Sign out everywhere (Cy), sign out (Bea desktop, Ada phone), public landing page ----
await step("sign out everywhere ends Cy's session", async () => {
  const { page } = cy;
  await page.goto(`${WEB}/settings#security`);
  await page.getByRole("button", { name: "Sign out everywhere" }).first().click();
  const token = await page.evaluate(() => JSON.parse(sessionStorage.getItem("agora.session") || "{}").accessToken);
  await page.getByRole("button", { name: "Sign out everywhere" }).last().click();
  // this device too: the tab drops its tokens and goes to sign-in
  await page.waitForURL(/\/signin/, { timeout: 20000 });
  check(!(await page.evaluate(() => sessionStorage.getItem("agora.session"))), "this tab still holds its session");
  const r = await page.evaluate(async ({ api, token }) => (await fetch(`${api}/v1/account/me`, { headers: { Authorization: `Bearer ${token}` } })).status, { api: API, token });
  console.log(`  after sign out everywhere, the old access token gets ${r} from the API (it lives until it expires)`);
});
await flow("sign out", "desktop", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/home`);
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.waitForURL((u) => !/\/(home|discover|settings)/.test(u.pathname), { timeout: 20000 });
  await page.goto(`${WEB}/home`);
  await page.waitForURL((u) => /\/signin|^\/$/.test(u.pathname) || u.href.startsWith(KC), { timeout: 20000 });
});
await flow("sign out", "phone", async () => {
  const { page } = ada;
  await setSize(ada, "phone");
  await page.goto(`${WEB}/home`);
  await page.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.waitForURL((u) => !/\/(home|discover|settings)/.test(u.pathname), { timeout: 20000 });
});
await both(bea, "public waitlist landing page", "/", "landing", async (page) => {
  await page.getByRole("heading", { level: 1 }).first().waitFor({ timeout: 15000 });
  await page.locator("#waitlist").waitFor({ timeout: 15000 });
});

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} steps passed`);
for (const f of failed) console.log(`  failed: ${f.name}: ${f.why}`);
console.log("\nflow x viewport:");
for (const [name, v] of Object.entries(table)) console.log(`  ${name.padEnd(52)} phone ${v.phone ?? "-   "}  desktop ${v.desktop ?? "-"}`);
console.log("\nUI gates by screen:");
for (const [name, v] of Object.entries(gateTable)) console.log(`  ${name.padEnd(28)} phone: ${v.phone ?? "-"} | desktop: ${v.desktop ?? "-"}`);
console.log("\nconsole errors, page errors and failed requests by screen:");
for (const [s, list] of Object.entries(errorsByScreen)) for (const e of [...new Set(list)]) console.log(`  ${s}: ${e}`);
writeFileSync(`${SHOTS}/core-summary.json`, JSON.stringify({ run: RUN, results, table, gateTable, errorsByScreen }, null, 1));
await browser.close();
process.exit(failed.length);
