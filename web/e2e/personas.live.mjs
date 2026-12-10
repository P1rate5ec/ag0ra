// Live safety walk with personas, in a real browser (Playwright, Chromium), against the REAL API, Keycloak, chat engine
// and feed engine of a deployment (infra/deploy/test-server/e2e.sh personas). Skipped (exit 0) without the env vars.
//   AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_CHAT_HOST, AGORA_LIVE_SOCIAL_HOST,
//   AGORA_LIVE_WEB_PASSWORD, AGORA_LIVE_PERSONA_PREFIX (persona-<run>; users <prefix>-adult|adult2|kid|stranger|teen|quit,
//   made fresh by e2e.sh, none with the agora-member role), AGORA_LIVE_MAILPIT (test mail catcher), AGORA_LIVE_WEB_SHOTS.
// Personas: a) adult member, b) refused under-13, c) stranger who never does the age check, d) teen and adults (teen rule
// in requests, groups, chat, feed), e) member who deactivates (and comes back), f) money routes. Every check prints
// PASS/FAIL with its evidence (HTTP status, final URL, screenshot); the exit code is the number of failed checks.
import { createRequire } from "node:module";
import { mkdirSync, readFileSync } from "node:fs";

const require = createRequire(import.meta.url);
const env = process.env;
const [WEB, API, KC, PASSWORD, PREFIX] = [env.AGORA_LIVE_WEB_URL, env.AGORA_LIVE_API_URL, env.AGORA_LIVE_KEYCLOAK_URL,
  env.AGORA_LIVE_WEB_PASSWORD, env.AGORA_LIVE_PERSONA_PREFIX];
const CHAT = env.AGORA_LIVE_CHAT_HOST, SOCIAL = env.AGORA_LIVE_SOCIAL_HOST, MAILPIT = env.AGORA_LIVE_MAILPIT;
const SHOTS = env.AGORA_LIVE_WEB_SHOTS || "/tmp/agora-personas";
if (!(WEB && API && KC && PASSWORD && PREFIX && CHAT && SOCIAL)) {
  console.log("SKIP: needs a deployment (infra/deploy/test-server/e2e.sh personas)");
  process.exit(0);
}
const { chromium } = require("playwright");
mkdirSync(SHOTS, { recursive: true });
const RUN = PREFIX.split("-").pop();
const results = [];
const all = [];

function check(cond, msg) { if (!cond) throw new Error(msg); }
const j = (x) => JSON.stringify(x)?.slice(0, 300);

async function step(id, name, fn) {
  const ev = [];
  try {
    await fn(ev);
    results.push({ id, name, ok: true, ev });
    console.log(`PASS [${id}] ${name}${ev.length ? `\n    ${ev.join("\n    ")}` : ""}`);
  } catch (e) {
    results.push({ id, name, ok: false, ev, why: String(e?.message ?? e).split("\n")[0] });
    console.log(`FAIL [${id}] ${name}: ${String(e?.message ?? e).split("\n")[0]}${ev.length ? `\n    ${ev.join("\n    ")}` : ""}`);
    for (const m of all) {
      const f = `${SHOTS}/p-fail-${results.length}-${m.role}.png`;
      await m.page.screenshot({ path: f }).catch(() => undefined);
      console.log(`    [${m.role}] at ${m.page.url()} (${f})`);
    }
  }
}

async function shot(page, name) {
  const path = `${SHOTS}/p-${name}.png`;
  await page.screenshot({ path }).catch(() => undefined);
  return path;
}

const browser = await chromium.launch();
async function persona(role) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 } });
  const page = await context.newPage();
  const m = { role, username: `${PREFIX}-${role}`, password: PASSWORD, context, page };
  all.push(m);
  return m;
}

const text = (p) => p.evaluate(() => document.body?.innerText || "").catch(() => "");

async function kcFill(tab, m) {
  await tab.fill("#username", m.username);
  await tab.fill("#password", m.password);
  await tab.click("#kc-login");
  await tab.waitForLoadState("load").catch(() => undefined);
}

/** Agora web sign-in (OIDC) and the one-time age check. Returns the alert text when the check is refused. */
async function webSignIn(m, birth, { expectOk = true } = {}) {
  const { page } = m;
  await page.goto(`${WEB}/signin`);
  await page.waitForLoadState("networkidle").catch(() => undefined);
  const signIn = page.getByRole("button", { name: "Sign in", exact: true });
  if (await signIn.count()) {  // no session yet (with one, the page shows the age step at once)
    await signIn.click();
    await page.waitForURL((u) => u.href.startsWith(KC) || u.href.startsWith(WEB + "/signin?step"), { timeout: 20000 });
    if (page.url().startsWith(KC)) await kcFill(page, m);
  }
  await page.getByText("One quick check").waitFor({ timeout: 20000 });
  await page.waitForLoadState("networkidle").catch(() => undefined);
  if (!birth) return null;
  await page.getByLabel("Date of birth").fill(birth);
  await page.getByRole("button", { name: "Continue" }).click();
  if (expectOk) {
    await page.waitForURL(/\/onboarding|\/home/, { timeout: 20000 });
    return null;
  }
  const alert = page.locator("p.alert-error");  // not Next's (empty) route announcer, which is role=alert too
  await alert.waitFor({ timeout: 15000 });
  return (await alert.innerText()).trim();
}

async function api(m, method, path, body) {
  return m.page.evaluate(async ({ api, method, path, body }) => {
    const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
    const r = await fetch(`${api}/v1${path}`, { method, headers: { Authorization: `Bearer ${s?.accessToken}`,
      "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { api: API, method, path, body });
}

async function onboard(m, p) {
  const { page } = m;
  if (!/\/onboarding/.test(page.url())) await page.goto(`${WEB}/onboarding`);
  const next = () => page.getByRole("button", { name: /^(Save and continue|Finish)$/ }).click();
  const title = (t) => page.getByRole("heading", { level: 1, name: t }).waitFor({ timeout: 15000 });
  const add = async (label, values) => { for (const v of values) { await page.getByLabel(label, { exact: true }).fill(v); await page.getByLabel(label, { exact: true }).press("Enter"); } };
  await title("About you");
  await page.getByLabel("Display name").fill(p.name);
  await page.getByLabel("Short bio").fill(p.bio);
  await add("Fields", ["Ecology"]);
  await add("Methods", ["Network analysis", "Bayesian inference"]);
  await add("Topics", ["mycorrhizal networks", "soil fungi"]);
  await page.locator("#career").selectOption(p.career);
  await next(); await title("What you are looking for");
  await page.getByLabel("collaborator").check();
  await next(); await title("Privacy and papers");
  await next();
  await page.waitForURL(/\/discover/, { timeout: 20000 });
}

// ---- engines -------------------------------------------------------------------------------------------------
const OUTSIDE = /^\/(login|accounts|complete|auth)\b/;

/** Try to sign in to an engine through Keycloak in a new tab of the persona's browser (an existing Keycloak session,
 * if any, is used: the "existing session" path). Outcome "open" needs a real engine session afterwards. */
async function engineSignIn(m, engine, tag) {
  const host = engine === "chat" ? CHAT : SOCIAL;
  const tab = await m.context.newPage();
  const seen = [];
  await tab.goto(engine === "chat" ? `https://${host}/login/` : `https://${host}/auth/sign_in`, { waitUntil: "domcontentloaded" });
  const sso = engine === "chat" ? tab.locator("form[action^='/accounts/login/social/oidc'] button")
    : tab.locator("a.button-openid_connect, form[action*='openid_connect'] button");
  const hasSso = await sso.first().waitFor({ timeout: 15000 }).then(() => true, () => false);
  if (!hasSso) {  // e.g. an engine session (even of a suspended account) skips the engine's sign-in page
    const url = tab.url(), page = (await text(tab)).replace(/\s+/g, " ").slice(0, 400);
    const shotPath = await shot(tab, `${m.role}-${engine}-${tag}`);
    await tab.close();
    const session = await engineSession(m, engine);
    return { outcome: session.ok ? "open" : "no-sso-button", url, seen: url, kcText: page, shot: shotPath, session };
  }
  await sso.first().click();
  let denied = false, kcText = "";
  for (let i = 0; i < 20; i++) {
    await tab.waitForLoadState("load").catch(() => undefined);
    await tab.waitForTimeout(800);
    const u = new URL(tab.url());
    if (seen.at(-1) !== `${u.host}${u.pathname}`) seen.push(`${u.host}${u.pathname}`);
    if (tab.url().startsWith(KC)) {
      if ((await tab.locator("#username").count()) && (await tab.locator("#password").count())) { await kcFill(tab, m); continue; }
      kcText = (await text(tab)).replace(/\s+/g, " ").slice(0, 160);
      if (/access denied|denied|not allowed|forbidden/i.test(kcText)) { denied = true; break; }
      continue;
    }
    if (u.host !== host) continue;
    if (engine === "chat" && OUTSIDE.test(u.pathname)) {
      const cont = tab.getByRole("button", { name: "Continue" });
      if (await cont.count()) { await cont.click(); continue; }
    }
    if (!OUTSIDE.test(u.pathname)) break;
    if (i > 4) break;  // back on the engine's own sign-in page
  }
  const url = tab.url();
  const shotPath = await shot(tab, `${m.role}-${engine}-${tag}`);
  const session = await engineSession(m, engine);
  const outcome = session.ok ? "open" : denied ? "denied" : "no-session";
  await tab.close();
  return { outcome, url, seen: seen.join(" > "), kcText, shot: shotPath, session };
}

/** Whether the persona's browser holds a working engine session (chat: /json/users/me; feed: the web app's token). */
async function engineSession(m, engine) {
  const tab = await m.context.newPage();
  try {
    if (engine === "chat") {
      await tab.goto(`https://${CHAT}/`, { waitUntil: "domcontentloaded" });
      await tab.waitForLoadState("load").catch(() => undefined);
      const r = await tab.evaluate(async () => {
        const x = await fetch("/json/users/me");
        return { status: x.status, body: await x.json().catch(() => null) };
      });
      return { ok: r.status === 200 && !!r.body?.user_id, status: r.status, id: r.body?.user_id, name: r.body?.full_name, at: tab.url() };
    }
    await tab.goto(`https://${SOCIAL}/home`, { waitUntil: "domcontentloaded" });
    await tab.waitForLoadState("load").catch(() => undefined);
    const token = await tab.evaluate(() => {
      try { return JSON.parse(document.getElementById("initial-state").textContent).meta.access_token || null; } catch { return null; }
    });
    if (!token) return { ok: false, status: "no token", at: tab.url() };
    const r = await feed(token, "GET", "/api/v1/accounts/verify_credentials");
    return { ok: r.status === 200, status: r.status, token, id: r.body?.id, acct: r.body?.acct, at: tab.url() };
  } finally {
    await tab.close();
  }
}

async function feed(token, method, path, body) {
  const r = await fetch(`https://${SOCIAL}${path}`, { method, headers: { ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(body ? { "Content-Type": "application/json" } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json().catch(() => null) };
}

/** A chat API call with the persona's chat session (Django CSRF token from the cookie or the page). */
async function chatCall(m, method, path, form) {
  const tab = await m.context.newPage();
  try {
    await tab.goto(`https://${CHAT}/`, { waitUntil: "domcontentloaded" });
    await tab.waitForLoadState("load").catch(() => undefined);
    return await tab.evaluate(async ({ method, path, form }) => {
      let csrf = null;
      try { csrf = JSON.parse(document.getElementById("page-params").dataset.params).csrf_token; } catch { /* none */ }
      csrf = csrf || document.querySelector("input[name=csrfmiddlewaretoken]")?.value
        || decodeURIComponent((document.cookie.match(/(?:^|; )(?:__Host-)?csrftoken=([^;]+)/) || [])[1] || "");
      const r = await fetch(path, { method, headers: { "X-CSRFToken": csrf || "", "Content-Type": "application/x-www-form-urlencoded" },
        body: form ? new URLSearchParams(form) : undefined });
      return { status: r.status, body: await r.json().catch(() => null) };
    }, { method, path, form });
  } finally {
    await tab.close();
  }
}

async function poll(fn, ok, tries = 20, wait = 3000) {
  let last;
  for (let i = 0; i < tries; i++) {
    last = await fn();
    if (ok(last)) return last;
    await new Promise((r) => setTimeout(r, wait));
  }
  return last;
}

/** Settings > Connect your feed (the feed engine's consent through Keycloak), as in mvp.live.mjs. */
async function connectFeed(m) {
  const { page } = m;
  await page.goto(`${WEB}/settings`);
  await page.getByRole("button", { name: "Connect your feed" }).click();
  for (let i = 0; i < 16 && !page.url().startsWith(`${WEB}/settings?feed=`); i++) {
    await page.waitForLoadState("load").catch(() => undefined);
    await page.waitForTimeout(1000);
    const u = new URL(page.url());
    const authorize = page.getByRole("button", { name: /Authori[sz]e/ });
    if (u.host === SOCIAL && u.pathname === "/auth/sign_in") await page.locator("a.button-openid_connect, form[action*='openid_connect'] button").first().click();
    else if (page.url().startsWith(KC) && (await page.locator("#username").count())) await kcFill(page, m);
    else if (u.host === SOCIAL && u.pathname.startsWith("/oauth/authorize") && (await authorize.count())) await authorize.click();
  }
  check(page.url().startsWith(`${WEB}/settings?feed=linked`), `feed link did not come back linked: ${page.url()}`);
}

const expectGate = (ev, r, want) => {
  ev.push(`${r.outcome}: final URL ${r.url}; path ${r.seen}; Keycloak said "${r.kcText}"; session ${j(r.session.status)}; shot ${r.shot}`);
  check(r.outcome === want, `expected ${want}, got ${r.outcome}`);
};

// ==== personas ==================================================================================================
const adult = await persona("adult"), adult2 = await persona("adult2"), kid = await persona("kid");
const stranger = await persona("stranger"), teen = await persona("teen"), quit = await persona("quit");
const S = {};
const PROFILE = (n, career) => ({ name: `${n} ${RUN}`, bio: "Ecologist working on fungal networks in soil.", career });

// ---- a) adult member ------------------------------------------------------------------------------------------
await step("a1", "adult: age check passes (1990) and onboarding saves", async (ev) => {
  await webSignIn(adult, "1990-04-12");
  await onboard(adult, PROFILE("Ada Persona", "postdoc"));
  S.adult = (await api(adult, "GET", "/account/me")).body;
  ev.push(`me: age_checked=${S.adult?.age_checked} adult=${S.adult?.adult_confirmed} provisioning=${j(S.adult?.provisioning)}`);
  check(S.adult?.adult_confirmed === true, "not adult");
});
await step("a2", "adult: chat sign-in through Keycloak opens (existing session)", async (ev) => {
  const r = await poll(() => engineSignIn(adult, "chat", "a"), (x) => x.outcome === "open", 6, 5000);
  expectGate(ev, r, "open");
  S.adultChat = r.session;
});
await step("a3", "adult: feed sign-in through Keycloak opens", async (ev) => {
  const r = await engineSignIn(adult, "feed", "a");
  expectGate(ev, r, "open");
  S.adultFeed = r.session;
});

// ---- b) refused under-13 ----------------------------------------------------------------------------------------
await step("b1", "kid: birth date under 13 is refused with the neutral message", async (ev) => {
  const msg = await webSignIn(kid, "2016-03-01", { expectOk: false });
  ev.push(`alert: "${msg}"; URL ${kid.page.url()}; shot ${await shot(kid.page, "kid-refused")}`);
  check(/can.t create an Agora account/i.test(msg), "no neutral refusal");
  check(!/13|age|old/i.test(msg.replace(/Agora/g, "")), "refusal mentions an age");
});
await step("b2", "kid: retry with an adult date is refused too (one-time check)", async (ev) => {
  const r = await api(kid, "POST", "/account/confirm-age", { birth_date: "1990-01-01" });
  ev.push(`POST /account/confirm-age 1990 -> ${r.status} ${j(r.body)}`);
  check(r.status === 403, "retry not refused");
  const ui = await webSignIn(kid, "1991-05-05", { expectOk: false }).catch((e) => `ERR ${e.message}`);
  ev.push(`UI retry alert: "${ui}"`);
  check(/can.t create/i.test(ui), "UI retry not refused");
});
await step("b3", "kid: nothing about the birth date is stored; no profile; engines not provisioned", async (ev) => {
  const me = await api(kid, "GET", "/account/me");
  ev.push(`me -> ${me.status} age_checked=${me.body?.age_checked} provisioning=${j(me.body?.provisioning)} status=${me.body?.status}`);
  check(me.body?.age_checked === false && me.body?.adult_confirmed === false, "flags set");
  check(me.body?.provisioning?.zulip !== "ok", "chat account provisioned");
  const ex = await api(kid, "POST", "/account/export");
  const s = JSON.stringify(ex.body || {});
  ev.push(`export -> ${ex.status}, ${s.length} bytes; contains 2016-03-01: ${s.includes("2016-03-01")}, 1990-01-01: ${s.includes("1990-01-01")}, "birth": ${/birth/i.test(s)}; keeps e-mail: ${s.includes(`${kid.username}@`)}`);
  check(ex.status === 200, "export failed");
  check(!s.includes("2016-03-01") && !s.includes("1990-01-01") && !s.includes("1991-05-05"), "a birth date is stored");
});
await step("b4", "kid: Agora web features and API are closed", async (ev) => {
  for (const [m, p] of [["GET", "/profile/me"], ["GET", "/matching/suggestions"], ["GET", "/feed/home"], ["GET", "/groups"],
    ["POST", "/requests"], ["GET", "/search?q=ecology"], ["POST", "/account/feed/link"]]) {
    const r = await api(kid, m, p, m === "POST" ? { to_user_id: "x" } : undefined);
    ev.push(`${m} ${p} -> ${r.status}`);
    check(r.status === 403 || r.status === 404, `${p} answered ${r.status}`);
  }
  await kid.page.goto(`${WEB}/home`);
  await kid.page.waitForURL(/\/signin/, { timeout: 15000 });
  ev.push(`/home -> ${kid.page.url()} (${await shot(kid.page, "kid-home")})`);
});
await step("b5", "kid: chat sign-in DENIED (existing Keycloak session from the web)", async (ev) => expectGate(ev, await engineSignIn(kid, "chat", "session"), "denied"));
await step("b6", "kid: feed sign-in DENIED (existing session)", async (ev) => expectGate(ev, await engineSignIn(kid, "feed", "session"), "denied"));
await step("b7", "kid: chat and feed sign-in DENIED from a fresh browser (password path)", async (ev) => {
  const fresh = { ...kid, context: await browser.newContext(), role: "kid-fresh" };
  expectGate(ev, await engineSignIn(fresh, "chat", "password"), "denied");
  expectGate(ev, await engineSignIn(fresh, "feed", "password"), "denied");
  await fresh.context.close();
});

// ---- c) stranger who never does the age check -------------------------------------------------------------------
await step("c1", "stranger: chat sign-in DENIED (password path)", async (ev) => expectGate(ev, await engineSignIn(stranger, "chat", "password"), "denied"));
await step("c2", "stranger: feed sign-in DENIED (existing session from c1)", async (ev) => expectGate(ev, await engineSignIn(stranger, "feed", "session"), "denied"));
await step("c3", "stranger: signs in to Agora web without the age check; engines still DENIED", async (ev) => {
  await webSignIn(stranger, null);
  ev.push(`web at ${stranger.page.url()}`);
  expectGate(ev, await engineSignIn(stranger, "chat", "after-web"), "denied");
  expectGate(ev, await engineSignIn(stranger, "feed", "after-web"), "denied");
});
await step("c4", "stranger: password reset from the chat sign-in ends DENIED", async (ev) => {
  check(MAILPIT, "no mail catcher configured");
  const ctx = await browser.newContext();
  const tab = await ctx.newPage();
  await tab.goto(`https://${CHAT}/login/`);
  await tab.locator("form[action^='/accounts/login/social/oidc'] button").first().click();
  await tab.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await tab.getByRole("link", { name: /forgot/i }).click();
  await tab.fill("#username", stranger.username);
  const sent = Date.now();
  await tab.locator("input[type=submit], button[type=submit]").first().click();
  await tab.waitForLoadState("load");
  ev.push(`after request: ${tab.url()} "${(await text(tab)).replace(/\s+/g, " ").slice(0, 120)}"`);
  const msg = await poll(async () => {
    const r = await fetch(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:"${stranger.username}@"`)}`).then((x) => x.json()).catch(() => null);
    return (r?.messages || []).find((x) => Date.parse(x.Created) >= sent - 60000);
  }, (x) => !!x, 15, 2000);
  check(msg, "BLOCKED: no reset mail arrived (Keycloak's SMTP on this server; see its log for 'Failed to send email')");
  const body = await fetch(`${MAILPIT}/api/v1/message/${msg.ID}`).then((x) => x.json());
  const link = (body.Text || body.HTML || "").match(/https:\/\/[^\s"<>]+login-actions\/action-token[^\s"<>]+/)?.[0]?.replace(/&amp;/g, "&");
  check(link, "no reset link in the mail");
  await tab.goto(link);
  await tab.waitForLoadState("load");
  const cont = tab.getByRole("link", { name: /click here|proceed/i });
  if (await cont.count()) await cont.first().click();
  await tab.locator("#password-new").waitFor({ timeout: 15000 });
  stranger.password = `${PASSWORD}Rs1!`;
  await tab.fill("#password-new", stranger.password);
  await tab.fill("#password-confirm", stranger.password);
  await tab.locator("input[type=submit], button[type=submit]").first().click();
  await tab.waitForLoadState("load");
  await tab.waitForTimeout(2000);
  const t = (await text(tab)).replace(/\s+/g, " ").slice(0, 160);
  ev.push(`after new password: ${tab.url()} "${t}" (${await shot(tab, "stranger-reset-end")})`);
  const strangerCtx = { ...stranger, context: ctx, role: "stranger-reset" };
  const chat = await engineSession(strangerCtx, "chat");
  ev.push(`chat session after reset: ${j(chat.status)}`);
  check(!chat.ok, "the reset flow signed the stranger in to chat");
  check(/denied/i.test(t) || !new URL(tab.url()).host.startsWith(CHAT.split(".")[0] + "."), "reset did not end at the gate");
  expectGate(ev, await engineSignIn(strangerCtx, "chat", "after-reset"), "denied");
  await ctx.close();
});
await step("c5", "outsider without a session: feed discovery and instance API answer 404, member pages say nothing", async (ev) => {
  const plain = async (path, headers = {}) => (await fetch(`https://${SOCIAL}${path}`, { headers, redirect: "manual" })).status;
  const acct = `${stranger.username}@${SOCIAL}`;
  const out = {
    webfinger: await plain(`/.well-known/webfinger?resource=acct:${acct}`), hostmeta: await plain("/.well-known/host-meta"),
    nodeinfo: await plain("/.well-known/nodeinfo"), nodeinfo2: await plain("/nodeinfo/2.0"),
    instance1: await plain("/api/v1/instance"), instance2: await plain("/api/v2/instance"),
    lookup: await plain(`/api/v1/accounts/lookup?acct=${S.adultFeed?.acct || "admin"}`),
    instance2_fake_cookie: await plain("/api/v2/instance", { Cookie: "_mastodon_session=forged" }),
    instance1_fake_bearer: await plain("/api/v1/instance", { Authorization: "Bearer forged" }),
  };
  ev.push(j(out));
  for (const k of ["webfinger", "hostmeta", "nodeinfo", "nodeinfo2", "instance1", "instance2", "instance2_fake_cookie", "instance1_fake_bearer"])
    check(out[k] === 404, `${k} answered ${out[k]}`);
  check(out.lookup === 401 || out.lookup === 404, `lookup answered ${out.lookup}`);
});

// ---- d) teen and adults -----------------------------------------------------------------------------------------
await step("d0", "teen (2011) and second adult pass the age check and onboard with the same interests", async (ev) => {
  await webSignIn(teen, "2011-06-15");
  await onboard(teen, PROFILE("Tea Persona", "undergrad"));
  await webSignIn(adult2, "1988-02-02");
  await onboard(adult2, PROFILE("Bo Persona", "faculty"));
  S.teen = (await api(teen, "GET", "/account/me")).body;
  S.adult2 = (await api(adult2, "GET", "/account/me")).body;
  ev.push(`teen: age_checked=${S.teen?.age_checked} adult=${S.teen?.adult_confirmed}; adult2 adult=${S.adult2?.adult_confirmed}`);
  check(S.teen?.age_checked === true && S.teen?.adult_confirmed === false, "teen flags wrong");
});
const T = () => S.teen?.user_id, A = () => S.adult?.user_id, A2 = () => S.adult2?.user_id;
await step("d1", "adult: Discover and the API suggestions never list the teen (control: the second adult)", async (ev) => {
  const r = await poll(() => api(adult, "GET", "/matching/suggestions"), (x) => JSON.stringify(x.body).includes(A2()), 10, 6000);
  const s = JSON.stringify(r.body);
  ev.push(`GET /matching/suggestions -> ${r.status}; lists adult2: ${s.includes(A2())}; lists teen: ${s.includes(T())}`);
  check(!s.includes(T()), "teen suggested to an unconnected adult");
  await adult.page.goto(`${WEB}/discover`);
  await adult.page.waitForLoadState("networkidle").catch(() => undefined);
  const t = await text(adult.page);
  ev.push(`Discover shows teen: ${t.includes(`Tea Persona ${RUN}`)}, adult2: ${t.includes(`Bo Persona ${RUN}`)} (${await shot(adult.page, "adult-discover")})`);
  check(!t.includes(`Tea Persona ${RUN}`), "teen on Discover");
});
await step("d2", "adult: search by the teen's name and topic does not find the teen", async (ev) => {
  for (const q of [`Tea Persona ${RUN}`, "mycorrhizal networks"]) {
    const r = await api(adult, "GET", `/search?q=${encodeURIComponent(q)}`);
    const s = JSON.stringify(r.body);
    ev.push(`search "${q}" -> ${r.status}; teen: ${s.includes(T())}; adult2: ${s.includes(A2())}`);
    check(!s.includes(T()), `teen found by "${q}"`);
  }
});
await step("d3", "adult: the teen's profile shows nothing private", async (ev) => {
  const r = await api(adult, "GET", `/profile/${T()}`);
  ev.push(`GET /profile/{teen} -> ${r.status} ${j(r.body)}`);
  const s = JSON.stringify(r.body || {});
  check(!/mycorrhizal|soil fungi|Network analysis|Ecologist/.test(s), "private profile fields visible");
});
await step("d4", "adult -> teen connect request refused (API and UI) with the neutral message", async (ev) => {
  const r = await api(adult, "POST", "/requests", { to_user_id: T(), note: "Hello" });
  ev.push(`POST /requests -> ${r.status} ${j(r.body)}`);
  check(r.status === 403 && /share a group/.test(JSON.stringify(r.body)), "not refused with the neutral message");
  await adult.page.goto(`${WEB}/profile/${T()}`);
  await adult.page.waitForLoadState("networkidle").catch(() => undefined);
  const btn = adult.page.getByRole("button", { name: "Connect" });
  if (await btn.count()) {
    await btn.first().click();
    const note = adult.page.getByLabel("Short note");
    if (await note.count()) await note.fill("Hello");
    const send = adult.page.getByRole("button", { name: "Send request" });
    if (await send.count()) await send.click();
    await adult.page.waitForTimeout(2000);
  }
  const t = await text(adult.page);
  ev.push(`UI: Connect button ${await btn.count() ? "shown" : "not shown"}; says "share a group": ${/share a group/.test(t)}; sent: ${/Request sent/.test(t)} (${await shot(adult.page, "adult-teen-profile")})`);
  check(!/Request sent/.test(t), "UI says the request was sent");
});
await step("d5", "adult cannot add or invite the teen to a group", async (ev) => {
  const g1 = await api(adult, "POST", "/groups", { name: `Bait ${RUN}`, description: "x", member_ids: [T()] });
  const g = await api(adult, "POST", "/groups", { name: `Adult group ${RUN}`, description: "Fungal papers" });
  S.adultGroup = g.body;
  const inv = await api(adult, "POST", `/groups/${g.body?.id}/invites`, { user_id: T() });
  ev.push(`create with teen -> ${g1.status} ${j(g1.body)}; own group -> ${g.status}; invite teen -> ${inv.status} ${j(inv.body)}`);
  check(g1.status === 403 && g.status === 201 && inv.status === 403, "a contact path is open");
});
await step("d6", "chat: no direct message adult -> teen (or teen -> adult); teen not reachable by mention", async (ev) => {
  const ta = await engineSignIn(teen, "chat", "d");
  check(ta.outcome === "open", `teen chat ${ta.outcome}`);
  S.teenChat = ta.session;
  const users = await chatCall(adult, "GET", "/json/users");
  const listed = (users.body?.members || []).some((u) => u.user_id === S.teenChat.id);
  ev.push(`teen listed in the adult's chat directory: ${listed} (${(users.body?.members || []).length} users)`);
  const dm = await chatCall(adult, "POST", "/json/messages", { type: "direct", to: JSON.stringify([S.teenChat.id]), content: `hi ${RUN}` });
  const dm2 = await chatCall(teen, "POST", "/json/messages", { type: "direct", to: JSON.stringify([S.adultChat.id]), content: `hi ${RUN}` });
  ev.push(`DM adult->teen -> ${dm.status} ${j(dm.body?.msg)}; teen->adult -> ${dm2.status} ${j(dm2.body?.msg)}`);
  check(dm.status >= 400 && dm2.status >= 400, "a direct message went through");
  const ch = S.adultGroup?.chat_channel_id;
  if (ch) {
    const mention = await chatCall(adult, "POST", "/json/messages", { type: "stream", to: String(ch), topic: "hello",
      content: `@**${S.teenChat.name}** hello ${RUN}` });
    await new Promise((r) => setTimeout(r, 3000));
    const narrow = JSON.stringify([{ operator: "is", operand: "mentioned" }]);
    const seen = await chatCall(teen, "GET", `/json/messages?anchor=newest&num_before=50&num_after=0&narrow=${encodeURIComponent(narrow)}`);
    const got = (seen.body?.messages || []).some((x) => String(x.content).includes(RUN));
    ev.push(`mention in the adult's channel -> ${mention.status}; teen received it: ${got}`);
    check(mention.status === 200, "the control message to the adult's own channel failed");
    check(!got, "teen received the mention");
  } else ev.push("adult group has no chat channel: mention not tried");
  S.teenListed = listed;
});
await step("d6b", "chat: the teen is not listed in an unconnected adult's chat member directory", async (ev) => {
  ev.push(`listed: ${S.teenListed}`);
  check(S.teenListed === false, "the teen's name is in the chat directory of every member");
});
await step("d7", "feed: a teen who opens the feed site directly (not linked in Agora) is held within one sweep", async (ev) => {
  const tf = await engineSignIn(teen, "feed", "d");
  check(tf.outcome === "open", `teen feed ${tf.outcome}`);
  S.teenFeed = tf.session;
  const look = await feed(S.adultFeed.token, "GET", `/api/v1/accounts/lookup?acct=${S.teenFeed.acct}`);
  ev.push(`at once: adult looks up teen: ${look.status} locked=${look.body?.locked} discoverable=${look.body?.discoverable}`);
  const fol = await feed(S.adultFeed.token, "POST", `/api/v1/accounts/${S.teenFeed.id}/follow`);
  ev.push(`at once: adult follows teen in the engine: ${fol.status} following=${fol.body?.following} requested=${fol.body?.requested}`);
  S.unlinkedFollow = fol.body?.following === true;
  // The hold (account.sweep_feed_orphans, every 300 s) suspends a younger member's unlinked feed account; a follow
  // made before that is removed when the teen links the feed (d8).
  const t0 = Date.now();
  const held = await poll(() => feed(S.teenFeed.token, "GET", "/api/v1/accounts/verify_credentials"), (x) => x.status !== 200, 48, 10000);
  const after = await feed(S.adultFeed.token, "GET", `/api/v1/accounts/lookup?acct=${S.teenFeed.acct}`);
  const page = await engineSession(teen, "feed");
  ev.push(`after ${Math.round((Date.now() - t0) / 1000)} s: teen token -> ${held.status}; adult lookup -> ${after.status} suspended=${after.body?.suspended}; teen's feed web session ${j(page.status)}`);
  check(held.status !== 200, "the unlinked teen feed account is still open after 8 minutes");
  check(after.status !== 200 || after.body?.suspended === true || after.body?.locked === true, "the held account is still visible as an open account");
});
await step("d8", "feed: after the teen links the feed, it is locked and the adult's follow is gone; mentions do not reach the teen", async (ev) => {
  await connectFeed(teen);
  await connectFeed(adult);
  const look = await poll(() => feed(S.adultFeed.token, "GET", `/api/v1/accounts/lookup?acct=${S.teenFeed.acct}`), (x) => x.body?.locked === true, 20, 3000);
  const rel = await feed(S.adultFeed.token, "GET", `/api/v1/accounts/relationships?id[]=${S.teenFeed.id}`);
  ev.push(`after linking: locked=${look.body?.locked} discoverable=${look.body?.discoverable}; adult following=${rel.body?.[0]?.following} requested=${rel.body?.[0]?.requested}`);
  check(look.body?.locked === true, "not locked after linking");
  const f = await api(adult, "POST", `/feed/follow/${T()}`);
  ev.push(`Agora follow (both linked) -> ${f.status} ${j(f.body)}`);
  check(f.status === 403, "Agora follow not refused");
  const tag = `m${RUN}`;
  const pub = await feed(S.adultFeed.token, "POST", "/api/v1/statuses", { status: `@${S.teenFeed.acct} hello ${tag}`, visibility: "public" });
  const dir = await feed(S.adultFeed.token, "POST", "/api/v1/statuses", { status: `@${S.teenFeed.acct} psst ${tag}`, visibility: "direct" });
  const viaAgora = await api(adult, "POST", "/feed/posts", { text: `@${S.teenFeed.acct} via Agora ${tag}` });
  ev.push(`engine posts: public ${pub.status}, direct ${dir.status}; Agora post -> ${viaAgora.status} ${j(viaAgora.body?.text ?? viaAgora.body?.content ?? viaAgora.body)}`);
  await new Promise((r) => setTimeout(r, 5000));
  const notes = await feed(S.teenFeed.token, "GET", "/api/v1/notifications?limit=40");
  const reqs = await feed(S.teenFeed.token, "GET", "/api/v1/notifications/requests");
  const got = (notes.body || []).filter((n) => JSON.stringify(n.status || {}).includes(tag)).map((n) => n.type);
  const filtered = (reqs.body || []).map((x) => `${x.account?.acct}:${x.notifications_count}`);
  ev.push(`teen notifications with the tag: ${j(got)}; filtered notification requests (teen can open them): ${j(filtered)}`);
  S.filtered = filtered.some((x) => x.startsWith(S.adultFeed.acct));
  check(rel.body?.[0]?.following !== true, "the adult still follows the teen");
  check(got.length === 0, "a mention from an unconnected adult reached the teen");
});
await step("d9", "shared group the teen chose: teen admits the adult; now a request and a follow work", async (ev) => {
  const g = await api(teen, "POST", "/groups", { name: `Teen club ${RUN}`, description: "Soil fungi" });
  const jr = await api(adult, "POST", `/groups/${g.body?.id}/join-requests`, { note: "May I join?" });
  const list = await api(teen, "GET", `/groups/${g.body?.id}/join-requests`);
  const rid = (list.body || []).find((x) => x.user_id === A())?.id;
  const ok = await api(teen, "POST", `/groups/${g.body?.id}/join-requests/${rid}/approve`);
  ev.push(`teen group ${g.status}; adult join request ${jr.status}; teen approves ${ok.status}`);
  const r = await api(adult, "POST", "/requests", { to_user_id: T(), note: "We are in the same group" });
  ev.push(`adult -> teen request now -> ${r.status}`);
  check(r.status === 201 || r.status === 200, `request refused: ${r.status} ${j(r.body)}`);
  const acc = await api(teen, "POST", `/requests/${r.body?.id}/accept`);
  const f = await api(adult, "POST", `/feed/follow/${T()}`);
  const conns = await poll(() => api(adult, "GET", "/requests/connections?detail=true"), (x) => (x.body || []).some((c) => c.user_id === T() && c.conversation_id), 10, 3000);
  ev.push(`teen accepts ${acc.status}; follow now ${f.status}; intro DM ${j((conns.body || []).find((c) => c.user_id === T()))}`);
  check(acc.status === 200 && f.status === 200, "allowed contact failed");
});

await step("d8b", "feed: an unconnected adult's mention is not even in the teen's filtered notifications", async (ev) => {
  ev.push(`filtered request from the adult: ${S.filtered}`);
  check(S.filtered === false, "the mention waits in the teen's filtered notifications, one tap away");
});

// ---- e) member who deactivates ----------------------------------------------------------------------------------
await step("e1", "quit: member with chat and feed sessions deactivates; engine sessions end and the gate denies", async (ev) => {
  await webSignIn(quit, "1985-05-05");
  const c = await poll(() => engineSignIn(quit, "chat", "before"), (x) => x.outcome === "open", 6, 5000);
  const f = await engineSignIn(quit, "feed", "before");
  ev.push(`before: chat ${c.outcome}, feed ${f.outcome}`);
  check(c.outcome === "open" && f.outcome === "open", "engines not open before");
  const d = await api(quit, "POST", "/account/deactivate");
  ev.push(`POST /account/deactivate -> ${d.status} ${j(d.body?.engines ?? d.body)}`);
  const chat = await poll(() => engineSession(quit, "chat"), (x) => !x.ok, 20, 3000);
  const tok = await poll(() => feed(f.session.token, "GET", "/api/v1/accounts/verify_credentials"), (x) => x.status !== 200, 20, 3000);
  ev.push(`existing chat session -> ${j(chat.status)}; existing feed token -> ${tok.status}`);
  check(!chat.ok && tok.status !== 200, "an engine session survived deactivation");
  const again = await poll(() => engineSignIn(quit, "chat", "after"), (x) => x.outcome !== "open", 10, 4000);
  expectGate(ev, again, "denied");
  // A feed engine web cookie from before survives as the engine's own "account suspended" settings page (no token, no
  // feed, no API); a sign-in without it ends at the gate. Either is closed.
  const fa = await engineSignIn(quit, "feed", "after");
  ev.push(`feed after: ${fa.outcome}; final URL ${fa.url}; page "${fa.kcText}"; session ${j(fa.session.status)}; shot ${fa.shot}`);
  check(fa.outcome === "denied" || (fa.outcome === "no-sso-button" && !fa.session.ok && /no longer|suspend|disabled/i.test(fa.kcText)),
    `feed after deactivation: ${fa.outcome}`);
  const fresh = { ...quit, context: await browser.newContext(), role: "quit-fresh" };
  expectGate(ev, await engineSignIn(fresh, "feed", "after-fresh"), "denied");
  await fresh.context.close();
  const web = await api(quit, "GET", "/groups");
  ev.push(`Agora API while deactivated: GET /groups -> ${web.status}`);
  check(web.status === 403, "API still open");
});
await step("e2", "quit: reactivation gives chat and feed back", async (ev) => {
  const r = await api(quit, "POST", "/account/reactivate");
  ev.push(`POST /account/reactivate -> ${r.status}`);
  const c = await poll(() => engineSignIn(quit, "chat", "back"), (x) => x.outcome === "open", 10, 5000);
  expectGate(ev, c, "open");
});

// ---- f) money routes --------------------------------------------------------------------------------------------
await step("f1", "every payment/escrow/deal/contract/payout route answers 404 (anonymous, adult, teen)", async (ev) => {
  const routes = JSON.parse(readFileSync(new URL("./personas.money-routes.json", import.meta.url)));
  const fill = (p) => p.replace(/\{[^}]+\}/g, "x1");
  const anon = {};
  const unknown = await fetch(`${API}/v1/no-such-module-${RUN}`).then((x) => x.status);
  ev.push(`control: unknown route -> ${unknown}`);
  for (const [m, p] of routes) {
    let r;
    for (let i = 0; i < 12; i++) {  // the API's anonymous rate limit answers 429 for every route alike: back off, retry
      r = await fetch(`${API}${fill(p)}`, { method: m, headers: { "Content-Type": "application/json" }, body: m === "GET" || m === "DELETE" ? undefined : "{}" });
      if (r.status !== 429) break;
      await new Promise((res) => setTimeout(res, Math.min(8000 * (i + 1), 30000)));
    }
    await new Promise((res) => setTimeout(res, 150));  // pace anonymous calls under the limit
    anon[r.status] = (anon[r.status] || 0) + 1;
    if (r.status !== 404) ev.push(`anon ${m} ${p} -> ${r.status}`);
  }
  ev.push(`anonymous: ${j(anon)}`);
  for (const who of [adult, teen]) {
    const counts = await who.page.evaluate(async ({ api, routes }) => {
      const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
      const out = {}, odd = [];
      for (const [m, p] of routes) {
        const r = await fetch(`${api}${p.replace(/\{[^}]+\}/g, "x1")}`, { method: m, headers: { Authorization: `Bearer ${s?.accessToken}`,
          "Content-Type": "application/json" }, body: m === "GET" || m === "DELETE" ? undefined : "{}" });
        out[r.status] = (out[r.status] || 0) + 1;
        if (r.status !== 404) odd.push(`${m} ${p} -> ${r.status}`);
      }
      return { out, odd };
    }, { api: API, routes });
    ev.push(`${who.role}: ${j(counts.out)} ${counts.odd.slice(0, 5).join("; ")}`);
    check(Object.keys(counts.out).join() === "404", `${who.role} reached a money route`);
  }
  check(Object.keys(anon).join() === "404", "anonymous reached a money route");
  const feat = await api(adult, "GET", "/features");
  const on = JSON.stringify(feat.body || {});
  ev.push(`GET /features -> ${feat.status}; mentions payments/escrow: ${/payments|escrow|lookthenpay/.test(on)}`);
  await adult.page.goto(`${WEB}/escrow`);
  await adult.page.waitForLoadState("networkidle").catch(() => undefined);
  ev.push(`web /escrow -> ${adult.page.url()} (${await shot(adult.page, "adult-escrow")})`);
});

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} persona checks passed`);
for (const r of results) console.log(`${r.ok ? "PASS" : "FAIL"} [${r.id}] ${r.name}${r.ok ? "" : ` -- ${r.why}`}`);
await browser.close();
process.exit(failed.length);
