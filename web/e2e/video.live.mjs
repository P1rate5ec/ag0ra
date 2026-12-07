// Live walk of a REAL video call on the server's own Jitsi, started from Agora (infra/deploy/test-server/e2e.sh video).
// Two fresh Keycloak members sign in, Bea sends a connect request, Ada accepts it on Requests, and both click
// "Join the video call" on their Requests screen. That Agora link (/meet/interview/<id>) fetches a per-viewer signed
// Jitsi link and sends the browser there. Chromium uses fake camera/microphone devices. Proven per member: the
// conference is joined, the other member is listed with their name, a remote video plays, and WebRTC stats show
// inbound audio and video bytes growing. Peer-to-peer is switched off (URL hash), so media goes through the videobridge
// (UDP 10000 on the public IP). Also proven refused: a third member's /v1/meet call (404), the bare room URL without
// a token, a token for a different room, a token with a changed signature, and an expired token
// (AGORA_LIVE_JITSI_EXPIRED, minted by e2e.sh inside the api container for AGORA_LIVE_JITSI_EXPIRED_ROOM).
// Exit code = number of failed steps. Tokens and signed URLs are never printed.
//   AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_WEB_PASSWORD, AGORA_LIVE_ADA,
//   AGORA_LIVE_BEA, AGORA_LIVE_CY, AGORA_LIVE_WEB_SHOTS, AGORA_LIVE_JITSI_EXPIRED(_ROOM)
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const env = process.env;
const WEB = env.AGORA_LIVE_WEB_URL;
const API = env.AGORA_LIVE_API_URL;
const KC = env.AGORA_LIVE_KEYCLOAK_URL;
const PASSWORD = env.AGORA_LIVE_WEB_PASSWORD;
const SHOTS = env.AGORA_LIVE_WEB_SHOTS || "/tmp";
if (!(WEB && API && KC && PASSWORD && env.AGORA_LIVE_ADA && env.AGORA_LIVE_BEA)) {
  console.log("SKIP: needs the test server (infra/deploy/test-server/e2e.sh video)");
  process.exit(0);
}
const { chromium } = require("playwright");
const RUN = Date.now().toString(36).slice(-5);
const results = [];
const members = [];
const state = {};
const check = (c, m) => { if (!c) throw new Error(m); };
const redact = (s) => String(s).replace(/jwt=[^&#\s"]+/g, "jwt=<redacted>").replace(/eyJ[\w-]+\.[\w-]+\.[\w-]+/g, "<jwt>");

async function step(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`PASS ${name} (${Date.now() - t0} ms)`);
  } catch (e) {
    results.push({ name, ok: false });
    console.log(`FAIL ${name}: ${redact(String(e?.message ?? e).split("\n").slice(0, 3).join(" | "))}`);
    for (const m of members) for (const [i, p] of m.context.pages().entries()) {
      const f = `${SHOTS}/video-fail-${results.length}-${m.username}-${i}.png`;
      await p.screenshot({ path: f }).catch(() => undefined);
      console.log(`  [${m.username}] page ${i} at ${redact(p.url())} (${f})`);
    }
  }
}

// Every RTCPeerConnection the page makes is kept in window.__pcs (for getStats). On the call site the URL hash turns
// peer-to-peer off (so the media path is the videobridge). The pre-join screen stays (overriding prejoinConfig in the
// URL makes Jitsi start without camera and microphone); the walk clicks "Join meeting" like a person.
const INIT = `(() => {
  const N = window.RTCPeerConnection;
  if (N && !window.__pcs) {
    window.__pcs = [];
    const W = function (...a) { const pc = new N(...a); window.__pcs.push(pc); return pc; };
    W.prototype = N.prototype; Object.setPrototypeOf(W, N);
    window.RTCPeerConnection = W;
  }
  if (location.hostname.startsWith("meet.") && !location.hash.includes("p2p"))
    history.replaceState(null, "", location.pathname + location.search +
      "#config.p2p.enabled=false&config.disableDeepLinking=true");
})();`;

async function member(browser, username) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 860 }, permissions: ["camera", "microphone"] });
  await context.addInitScript(INIT);
  const page = await context.newPage();
  page.on("pageerror", (e) => console.log(`  [${username}] page error: ${redact(e.message).slice(0, 200)}`));
  const m = { context, page, username };
  members.push(m);
  return m;
}

async function apiAs(page, method, path, body) {
  return page.evaluate(async ({ api, method, path, body }) => {
    const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
    const r = await fetch(`${api}/v1${path}`, { method, headers: { Authorization: `Bearer ${s?.accessToken}`,
      "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { api: API, method, path, body });
}

async function signIn(m, name) {
  const { page } = m;
  await page.goto(`${WEB}/signin`);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await page.fill("#username", m.username);
  await page.fill("#password", PASSWORD);
  await page.click("#kc-login");
  await page.getByText("One quick check").waitFor({ timeout: 30000 });
  await page.waitForLoadState("networkidle");
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.waitForURL(/\/onboarding|\/home|\/discover/, { timeout: 45000 });
  for (const [s, data] of [["basics", { display_name: name, bio: "Video call live check." }],
    ["research", { fields: ["Ecology"], methods: ["Bayesian inference"], topics: ["soil fungi"] }],
    ["goals", { career_stage: "postdoc", goals: ["collaborator"] }]]) {
    const r = await apiAs(page, "PUT", "/profile/onboarding", { step: s, data });
    check(r.status < 300, `onboarding ${s}: ${r.status}`);
  }
  for (let i = 0; i < 12; i++) {  // skip what is left, as the web app's "skip" does, so the app lets the member in
    const st = (await apiAs(page, "GET", "/profile/onboarding")).body;
    if (!st?.next_step) break;
    await apiAs(page, "PUT", "/profile/onboarding", { step: st.next_step, data: {}, skip: true });
  }
  check((await apiAs(page, "GET", "/profile/onboarding")).body?.completed, "onboarding not completed");
  m.name = name;
  m.id = (await apiAs(page, "GET", "/account/me")).body?.user_id;
  check(m.id, "no user id from /account/me");
}

/** Click "Join the video call" on the Requests screen; the call opens in a new tab through /meet/<kind>/<ref>. */
async function joinFromRequests(m, box) {
  const { page, context } = m;
  await page.goto(`${WEB}/requests`);
  if (box === "outgoing") await page.getByRole("tab", { name: "Outgoing" }).click();
  const link = page.getByRole("link", { name: "Join the video call" }).first();
  await link.waitFor({ timeout: 20000 });
  const href = await link.getAttribute("href");
  check(/\/meet\/interview\/[\w-]+$/.test(href ?? ""), `call link is not an Agora /meet link: ${redact(href)}`);
  state.interviewId = href.split("/").pop();
  // The Agora call page opens in the same tab (the session is per tab); a new tab is handled too.
  const popup = (await link.getAttribute("target")) === "_blank" ? context.waitForEvent("page", { timeout: 20000 }) : null;
  await link.click();
  m.call = popup ? await popup : page;
  m.call.on("pageerror", (e) => console.log(`  [${m.username}] call page error: ${redact(e.message).slice(0, 200)}`));
  await m.call.waitForURL((u) => u.hostname.startsWith("meet."), { timeout: 30000 });
  m.jwt = new URL(m.call.url()).searchParams.get("jwt");  // kept for the refusal checks (Jitsi drops it from the URL)
  check(m.jwt, "the call page was opened without a signed token");
  state.room = new URL(m.call.url()).pathname.slice(1);
  state.meetOrigin = new URL(m.call.url()).origin;
}

/** Click the pre-join "Join meeting" button when Jitsi shows it, then wait until the conference is joined. */
async function enterCall(p) {
  const btn = p.locator('[data-testid="prejoin.joinMeeting"]');
  await btn.waitFor({ timeout: 30000 }).then(() => btn.click(), () => undefined);
  await joined(p);
}

const joined = (p, timeout = 60000) => p.waitForFunction(() => window.APP?.conference?.isJoined?.() === true, null,
  { timeout, polling: 500 });

/** Sum of inbound-rtp bytes per kind over every peer connection on the page, and the active candidate pair type. */
const inbound = (p) => p.evaluate(async () => {
  const out = { audio: 0, video: 0, sent: 0, pcs: 0, path: [], muted: null };
  try {
    out.muted = { a: window.APP.conference.isLocalAudioMuted?.(), v: window.APP.conference.isLocalVideoMuted?.() };
  } catch { /* not in a call */ }
  for (const pc of window.__pcs || []) {
    if (pc.connectionState === "closed") continue;
    out.pcs += 1;
    const stats = await pc.getStats();
    stats.forEach((s) => {
      if (s.type === "inbound-rtp" && (s.kind === "audio" || s.kind === "video")) out[s.kind] += s.bytesReceived || 0;
      if (s.type === "outbound-rtp") out.sent += s.bytesSent || 0;
      if (s.type === "candidate-pair" && s.nominated && s.state === "succeeded") {
        const r = stats.get(s.remoteCandidateId);
        if (r) out.path.push(`${r.candidateType}/${r.protocol}:${r.port}`);
      }
    });
  }
  return out;
});

/** A Jitsi page that must NOT get into the conference: wait, then read Jitsi's own connection/conference error. */
async function refused(m, url, label) {
  const p = await m.context.newPage();
  try {
    await p.goto(url);
    const btn = p.locator('[data-testid="prejoin.joinMeeting"]');
    await btn.waitFor({ timeout: 8000 }).then(() => btn.click(), () => undefined);
    const ok = await joined(p, 20000).then(() => true, () => false);
    check(!ok, `${label}: the conference was joined`);
    const why = await p.evaluate(() => {
      const st = window.APP?.store?.getState?.() ?? {};
      const c = st["features/base/connection"]?.error, f = st["features/base/conference"]?.error;
      return [c?.name, c?.message, f?.name].filter(Boolean).join(" / ") || document.body.innerText.slice(0, 160);
    });
    console.log(`  ${label}: refused (${redact(why).replace(/\s+/g, " ")})`);
    await p.screenshot({ path: `${SHOTS}/video-refused-${label.replace(/\W+/g, "-")}.png` }).catch(() => undefined);
  } finally {
    await p.close();
  }
}

const browser = await chromium.launch({ args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
  "--autoplay-policy=no-user-gesture-required"] });
const ada = await member(browser, env.AGORA_LIVE_ADA);
const bea = await member(browser, env.AGORA_LIVE_BEA);

await step("ada: sign in through Keycloak, age check, profile", () => signIn(ada, `Ada ${RUN}`));
await step("bea: sign in through Keycloak, age check, profile", () => signIn(bea, `Bea ${RUN}`));
await step("bea: send Ada a connect request", async () => {
  const r = await apiAs(bea.page, "POST", "/requests", { to_user_id: ada.id, note: "Shall we have a quick call?" });
  check(r.status === 201, `create request: ${r.status}`);
});
await step("ada: accept the request on Requests", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/requests`);
  const card = page.locator("article", { hasText: bea.name });
  await card.getByRole("button", { name: "Accept" }).click();
  await card.getByRole("link", { name: "Join the video call" }).waitFor({ timeout: 20000 });
});
await step("ada: 'Join the video call' opens the signed Jitsi room and joins", async () => {
  await joinFromRequests(ada, "incoming");
  await enterCall(ada.call);
});
await step("bea: 'Join the video call' (Outgoing) lands in the same room and joins", async () => {
  const roomA = state.room;
  await joinFromRequests(bea, "outgoing");
  check(state.room === roomA, "Bea was sent to a different room");
  await enterCall(bea.call);
});
for (const [me, other] of [[ada, bea], [bea, ada]]) {
  await step(`${me.username.split("-").pop()}: sees ${other.name} in the call and a playing remote video`, async () => {
    await me.call.waitForFunction((name) => (window.APP.conference.listMembers?.() ?? [])
      .some((p) => (p.getDisplayName?.() ?? "") === name), other.name, { timeout: 30000, polling: 500 });
    const names = await me.call.evaluate(() => window.APP.conference.listMembers().map((p) => p.getDisplayName()));
    console.log(`  [${me.username}] remote participants: ${JSON.stringify(names)}`);
    await me.call.waitForFunction(() => [...document.querySelectorAll("video")]
      .some((v) => !v.id?.includes("localVideo") && v.videoWidth > 0 && !v.paused), null, { timeout: 30000, polling: 500 });
  });
}
for (const m of [ada, bea]) {
  await step(`${m.username.split("-").pop()}: WebRTC inbound audio and video bytes grow (through the videobridge)`, async () => {
    const a = await inbound(m.call);
    await m.call.waitForTimeout(5000);
    const b = await inbound(m.call);
    console.log(`  [${m.username}] pcs=${b.pcs} path=${JSON.stringify(b.path)} muted=${JSON.stringify(b.muted)} sent ${a.sent}->${b.sent} B, audio ${a.audio}->${b.audio} B, video ${a.video}->${b.video} B`);
    check(b.audio > a.audio && b.video > a.video, "inbound bytes did not grow");
    check(b.video - a.video > 20000, "less than 20 kB of video in 5 s");
    const p2p = await m.call.evaluate(() => window.APP.conference.isP2PActive?.());
    check(!p2p, "the call went peer-to-peer, not through the videobridge");
  });
}
await step("refused: a member who is not in the interview gets 404 from /v1/meet", async () => {
  if (!env.AGORA_LIVE_CY) throw new Error("AGORA_LIVE_CY not set");
  const cy = await member(browser, env.AGORA_LIVE_CY);
  await signIn(cy, `Cy ${RUN}`);
  const r = await apiAs(cy.page, "GET", `/meet/interview/${state.interviewId}`);
  check(r.status === 404, `expected 404, got ${r.status}`);
});
await step("refused: the bare room URL without a token", () => refused(ada, `${state.meetOrigin}/${state.room}`, "unsigned"));
await step("refused: a valid token used for another room", async () => {
  const tok = ada.jwt;
  await refused(ada, `${state.meetOrigin}/agora-${RUN}-elsewhere?jwt=${tok}`, "wrong-room");
});
await step("refused: a token whose payload was changed (bad signature)", async () => {
  const [h, p, s] = ada.jwt.split(".");
  const claims = JSON.parse(Buffer.from(p, "base64url").toString());
  claims.exp += 3600;
  const forged = `${h}.${Buffer.from(JSON.stringify(claims)).toString("base64url")}.${s}`;
  await refused(ada, `${state.meetOrigin}/${state.room}?jwt=${forged}`, "bad-signature");
});
await step("refused: an expired token", async () => {
  check(env.AGORA_LIVE_JITSI_EXPIRED && env.AGORA_LIVE_JITSI_EXPIRED_ROOM, "no expired token from e2e.sh");
  await refused(ada, `${state.meetOrigin}/${env.AGORA_LIVE_JITSI_EXPIRED_ROOM}?jwt=${env.AGORA_LIVE_JITSI_EXPIRED}`, "expired");
});
for (const m of [ada, bea]) if (m.call) await m.call.screenshot({ path: `${SHOTS}/video-call-${m.username}.png` }).catch(() => undefined);

await browser.close();
const failed = results.filter((r) => !r.ok).length;
console.log(`\n${results.length - failed}/${results.length} steps passed`);
process.exit(failed);
