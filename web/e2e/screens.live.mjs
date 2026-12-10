// Live check of the surveys and secure-messages screens against the REAL API (fresh database, Keycloak sign-in,
// mock mode off). Two members: they connect; both set up an OpenPGP device in the browser (keys made in Chromium),
// exchange an encrypted, disappearing message and compare safety numbers; the server only ever holds ciphertext. Then a
// free group poll: ada builds and publishes it, bea answers, ada closes it and sees the minimum-count rule (1 < 3).
// Run by scripts/live_screens.sh; skipped (exit 0) without its env vars. The exit code is the number of failed steps.
// Launch-aware: both features are switched off at launch (docs/RELEASE.md). The walk reads GET /v1/features; while a
// module is off its steps are not run (listed as OFF, never counted as passes) and the walk checks instead that its
// screen shows "Not available yet" and that the API refuses it with 404.
//   AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_WEB_PASSWORD, AGORA_LIVE_WEB_SHOTS
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const env = process.env;
const WEB = env.AGORA_LIVE_WEB_URL;
const API = env.AGORA_LIVE_API_URL;
const KC = env.AGORA_LIVE_KEYCLOAK_URL;
const PASSWORD = env.AGORA_LIVE_WEB_PASSWORD;
// Overridable so a deployment can use fresh members per run (infra/deploy/test-server/e2e.sh).
const ADA_U = env.AGORA_LIVE_ADA || "weblive-ada";
const BEA_U = env.AGORA_LIVE_BEA || "weblive-bea";
const SHOTS = env.AGORA_LIVE_WEB_SHOTS || "/tmp/agora-screens/shots";
if (!(WEB && API && KC && PASSWORD)) {
  console.log("SKIP: needs the live-local harness (scripts/live_screens.sh)");
  process.exit(0);
}
const { chromium } = require("playwright");
const RUN = Date.now().toString(36).slice(-5);
const results = [];
const st = {};

async function step(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`PASS ${name}`);
  } catch (e) {
    results.push({ name, ok: false });
    const slug = name.replace(/[^a-z0-9]+/gi, "-").slice(0, 40);
    for (const m of [ada, bea]) await m.page.screenshot({ path: `${SHOTS}/FAIL-${slug}-${m.username}.png`, fullPage: true }).catch(() => {});
    console.log(`FAIL ${name}: ${String(e?.message ?? e).split("\n").slice(0, 3).join(" | ")}`);
  }
}
const check = (c, m) => { if (!c) throw new Error(m); };
let FEATURES = null;
const offSteps = [];
/** Run `fn` as a step when `module` is on for this member; otherwise record it as not run. */
async function gated(module, name, fn) {
  if (FEATURES?.modules?.[module]) return step(name, fn);
  offSteps.push(name);
  console.log(`OFF  ${name} (module ${module} is switched off on this server)`);
}
/** While a module is off: its page shows "Not available yet", nothing links to it, and its API answers 404. */
async function hiddenWhileOff(module, path, probe) {
  if (FEATURES?.modules?.[module]) return;
  await step(`${module}: hidden while off (${path} shows "Not available yet", GET ${probe} is 404)`, async () => {
    const { page } = ada;
    await page.goto(`${WEB}${path}`);
    await page.getByRole("heading", { name: "Not available yet" }).waitFor({ timeout: 20000 });
    check((await page.locator(`a[href="${path}"]`).count()) === 0, `${path} is linked while ${module} is off`);
    const r = await apiAs(page, "GET", probe);
    check(r.status === 404, `GET ${probe} -> ${r.status}`);
  });
}

async function member(browser, username) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await context.newPage();
  page.on("pageerror", (e) => console.log(`  [${username}] page error: ${e.message}`));
  page.on("console", (msg) => { if (msg.type() === "warning") console.log(`  [${username}] ${msg.text().slice(0, 300)}`); });
  return { context, page, username };
}

async function apiAs(page, method, path, body) {
  return page.evaluate(async ({ api, method, path, body }) => {
    const s = JSON.parse(sessionStorage.getItem("agora.session") || "null");
    const r = await fetch(`${api}/v1${path}`, { method, headers: { Authorization: `Bearer ${s?.accessToken}`,
      "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { api: API, method, path, body });
}

async function signIn(m) {
  const { page } = m;
  await page.goto(`${WEB}/signin`);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await page.fill("#username", m.username);
  await page.fill("#password", PASSWORD);
  await page.click("#kc-login");
  await page.getByText("One quick check").waitFor({ timeout: 30000 });
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.waitForURL(/\/onboarding|\/home|\/discover/, { timeout: 20000 });
  const steps = [
    ["basics", { display_name: `${m.username} ${RUN}`, bio: "Researcher testing the screens." }],
    ["research", { fields: ["Ecology"], methods: ["Bayesian inference"], topics: ["soil fungi"] }],
    ["goals", { career_stage: "postdoc", goals: ["collaborator"] }],
    ["open", { open_questions: ["How do fungal networks respond to drought?"] }],
  ];
  for (const [s, data] of steps) {
    const r = await apiAs(page, "PUT", "/profile/onboarding", { step: s, data });
    check(r.status < 300, `onboarding ${s}: ${r.status}`);
  }
  m.id = (await apiAs(page, "GET", "/account/me")).body.user_id;
}

async function setUpDevice(m, pass) {
  const { page } = m;
  await page.goto(`${WEB}/secure`);
  await page.getByLabel(/Passphrase \(at least/).fill(pass);
  await page.getByLabel("Passphrase again").fill(pass);
  await page.getByRole("button", { name: /Create keys/ }).click();
  await page.getByText(/Device unlocked/).waitFor({ timeout: 60000 });
}

const browser = await chromium.launch({ args: ["--disable-dev-shm-usage"] });
const ada = await member(browser, ADA_U);
const bea = await member(browser, BEA_U);

await step("both members sign in; bea connects with ada", async () => {
  await signIn(ada);
  await signIn(bea);
  const r = await apiAs(bea.page, "POST", "/requests", { to_user_id: ada.id, note: "Hello Ada, secure messages test." });
  check(r.status < 300, `request ${r.status}`);
  const a = await apiAs(ada.page, "POST", `/requests/${r.body.id}/accept`, {});
  check(a.status < 300, `accept ${a.status}`);
});

FEATURES = (await apiAs(ada.page, "GET", "/features").catch(() => ({ body: null }))).body;
console.log(`  features on: ${Object.keys(FEATURES?.modules ?? {}).sort().join(", ") || "(could not read /v1/features)"}`);
await hiddenWhileOff("securemsg", "/secure", "/securemsg/config");
await hiddenWhileOff("surveys", "/surveys", "/surveys/mine");

await gated("securemsg", "secure: API reports OpenPGP only (post-quantum off)", async () => {
  const r = await apiAs(ada.page, "GET", "/securemsg/config");
  check(r.status === 200 && r.body.pq_enabled === false && r.body.suites.join() === "openpgp", JSON.stringify(r.body));
});

await gated("securemsg", "secure: both set up a device in the browser; only public keys reach the server", async () => {
  await setUpDevice(ada, `ada passphrase ${RUN}`);
  check(await ada.page.getByLabel("Encryption").count() === 0, "post-quantum choice shown while off");
  await setUpDevice(bea, `bea passphrase ${RUN}`);
  const d = await apiAs(ada.page, "GET", "/securemsg/devices/me");
  check(d.body.devices.length === 1 && d.body.devices[0].openpgp_key.includes("PUBLIC KEY") && !JSON.stringify(d.body).includes("PRIVATE"), "device listing");
  await ada.page.screenshot({ path: `${SHOTS}/secure-unlocked.png`, fullPage: true });
});

await gated("securemsg", "secure: ada sends a disappearing message; the mailbox holds only a PGP MESSAGE", async () => {
  const { page } = ada;
  await page.getByLabel(new RegExp(`${BEA_U} ${RUN}`)).check();
  await page.getByRole("button", { name: "Start" }).click();
  const thread = page.getByRole("region", { name: /Conversation with/ });
  await thread.getByLabel("Message", { exact: true }).fill(`soil samples arrive Tuesday ${RUN}`);
  await thread.getByLabel("Disappear after").selectOption("3600");
  const sent = page.waitForResponse((r) => r.url() === `${API}/v1/securemsg/messages`);
  await thread.getByRole("button", { name: "Send encrypted" }).click();
  check((await sent).status() === 200, "send not 200");
  await thread.getByText(`soil samples arrive Tuesday ${RUN}`).waitFor();
  const devs = await apiAs(bea.page, "GET", "/securemsg/devices/me");
  const inbox = await apiAs(bea.page, "POST", "/securemsg/inbox/fetch", { device_id: devs.body.devices[0].device_id });
  const item = inbox.body.items[0];
  check(item && item.ciphertext.startsWith("-----BEGIN PGP MESSAGE-----") && !JSON.stringify(inbox.body).includes("soil samples"), "inbox not ciphertext-only");
});

await gated("securemsg", "secure: bea decrypts it, sees the expiry, and both see the same safety number", async () => {
  const { page } = bea;
  await page.getByRole("button", { name: "Check for messages" }).click();
  await page.getByRole("button", { name: new RegExp(`${ADA_U} ${RUN}`) }).click();
  const thread = page.getByRole("region", { name: /Conversation with/ });
  await thread.getByText(`soil samples arrive Tuesday ${RUN}`).waitFor({ timeout: 20000 });
  await thread.getByText(/disappears in/).first().waitFor();
  await thread.getByRole("button", { name: "Verify" }).click();
  const beaNum = await thread.getByLabel("Safety number").textContent();
  const at = ada.page.getByRole("region", { name: /Conversation with/ });
  await at.getByRole("button", { name: "Verify" }).click();
  const adaNum = await at.getByLabel("Safety number").textContent();
  check(beaNum && beaNum.replace(/\s+/g, " ").trim() === adaNum?.replace(/\s+/g, " ").trim(), `numbers differ: ${beaNum} / ${adaNum}`);
  await thread.getByRole("button", { name: /mark verified/ }).click();
  await thread.getByText("verified", { exact: true }).waitFor();
  await page.screenshot({ path: `${SHOTS}/secure-conversation.png`, fullPage: true });
});

await gated("securemsg", "secure: bea replies; ada reads it; delivered items are deleted from the server", async () => {
  const thread = bea.page.getByRole("region", { name: /Conversation with/ });
  await thread.getByLabel("Message", { exact: true }).fill(`great, thanks ${RUN}`);
  await thread.getByRole("button", { name: "Send encrypted" }).click();
  await thread.getByText(`great, thanks ${RUN}`).waitFor();
  await ada.page.getByRole("button", { name: "Check for messages" }).click();
  await ada.page.getByRole("region", { name: /Conversation with/ }).getByText(`great, thanks ${RUN}`).waitFor({ timeout: 20000 });
  const devs = await apiAs(ada.page, "GET", "/securemsg/devices/me");
  const left = await apiAs(ada.page, "POST", "/securemsg/inbox/fetch", { device_id: devs.body.devices[0].device_id });
  check(left.body.items.length === 0, "ada's mailbox not emptied after ack");
});

await gated("securemsg", "secure: after reload the device unlocks with the passphrase and keeps the conversation", async () => {
  const { page } = ada;
  await page.reload();
  await page.getByLabel("Passphrase").fill(`ada passphrase ${RUN}`);
  await page.getByRole("button", { name: "Unlock" }).click();
  await page.getByText(/Device unlocked/).waitFor({ timeout: 30000 });
  await page.getByRole("button", { name: new RegExp(`${BEA_U} ${RUN}`) }).click();
  await page.getByRole("list", { name: "Messages" }).getByText(`great, thanks ${RUN}`).waitFor();
});

await gated("surveys", "surveys: ada builds and publishes a free group poll", async () => {
  const g = await apiAs(ada.page, "POST", "/groups", { name: `Poll group ${RUN}`, member_ids: [bea.id] });
  check(g.status === 201, `group ${g.status}`);
  const { page } = ada;
  await page.goto(`${WEB}/surveys`);
  await page.getByRole("tab", { name: "New survey" }).click();
  await page.getByLabel("Group").selectOption({ label: `Poll group ${RUN}` });
  await page.getByLabel("Title").fill(`Which paper next ${RUN}`);
  const q1 = page.getByRole("group", { name: "Question 1" });
  await q1.getByLabel("Question text").fill("Pick one");
  await q1.getByLabel(/Options/).fill("Paper A\nPaper B");
  await page.getByRole("button", { name: /Add a question/ }).click();
  const q2 = page.getByRole("group", { name: "Question 2" });
  await q2.getByLabel("Type").selectOption("scale");
  await q2.getByLabel("Question text").fill("How keen are you?");
  const created = page.waitForResponse((r) => r.url() === `${API}/v1/surveys` && r.request().method() === "POST");
  await page.getByRole("button", { name: "Save draft" }).click();
  const c = await created;
  check(c.status() === 201, `create ${c.status()} ${await c.text()}`);
  st.poll = (await c.json()).id;
  await page.waitForURL(new RegExp(`/surveys/${st.poll}$`));
  await page.getByText("Free (group poll)").waitFor();
  const pub = page.waitForResponse((r) => r.url().endsWith(`/surveys/${st.poll}/publish`));
  await page.getByRole("button", { name: "Publish" }).click();
  check((await pub).status() === 200, "publish not 200");
  await page.getByText("live", { exact: true }).waitFor();
});

await gated("surveys", "surveys: bea answers anonymously from the Answer tab", async () => {
  const { page } = bea;
  await page.goto(`${WEB}/surveys`);
  await page.getByRole("link", { name: `Which paper next ${RUN}` }).click();
  await page.getByLabel("Paper B").check();
  await page.getByLabel("4", { exact: true }).check();
  await page.waitForTimeout(4500); // the API refuses answers faster than 2 s per question
  const ans = page.waitForResponse((r) => r.url().endsWith(`/surveys/${st.poll}/answers`));
  await page.getByRole("button", { name: "Send answers" }).click();
  const r = await ans;
  check(r.status() === 200, `answer ${r.status()} ${await r.text()}`);
  await page.getByText(/recorded anonymously/).waitFor();
  await page.screenshot({ path: `${SHOTS}/survey-answered.png`, fullPage: true });
});

await gated("surveys", "surveys: ada closes it; one answer is below the minimum of 3, so no totals are shown", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/surveys/${st.poll}`);
  await page.getByText("Results appear when the poll closes").or(page.getByText(/Group poll results appear/)).first().waitFor();
  await page.getByRole("button", { name: "Close now" }).click();
  await page.getByText(/at least 3 people have answered/).waitFor({ timeout: 20000 });
  await page.screenshot({ path: `${SHOTS}/survey-results.png`, fullPage: true });
});

await gated("surveys", "surveys: the ad review tab is hidden from members and the queue answers 403", async () => {
  await ada.page.goto(`${WEB}/surveys`);
  check(await ada.page.getByRole("tab", { name: "Ad review" }).count() === 0, "ad review tab visible to a member");
  const r = await apiAs(ada.page, "GET", "/surveys/review/queue");
  check(r.status === 403, `queue ${r.status}`);
});

await browser.close();
const failed = results.filter((r) => !r.ok).length;
console.log(`${results.length - failed}/${results.length} passed; ${offSteps.length} steps not run because their module is off`);
process.exit(failed);
