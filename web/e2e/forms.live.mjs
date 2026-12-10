// Live check of the registry screens fixed after the review of 736d350 (LIVE-06x): opens each screen in Chromium as a
// signed-in Keycloak member against the REAL API (fresh database, feature flags on) and submits its main form once,
// asserting a 2xx from the API; group-scoped lists that used to 422 must load. Launch-aware: the server's GET
// /v1/features decides; a screen whose module is switched off is not submitted (that would only test a 404) but must
// show "Not available yet" and must not be linked; nothing off is counted as a pass of its form. Also checks the
// age gate (a member who has not confirmed gets 403 on group create) and group join requests. Run by scripts/live_forms.sh; skipped (exit 0)
// without its env vars. The exit code is the number of failed steps.
//   AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_KEYCLOAK_URL, AGORA_LIVE_WEB_PASSWORD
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
const CY_U = env.AGORA_LIVE_CY || "forms-cy";
if (!(WEB && API && KC && PASSWORD)) {
  console.log("SKIP: needs the live-local harness (scripts/live_forms.sh)");
  process.exit(0);
}
const { chromium } = require("playwright");
const RUN = Date.now().toString(36).slice(-5);
const results = [];

async function step(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
    console.log(`PASS ${name}`);
  } catch (e) {
    results.push({ name, ok: false, why: String(e?.message ?? e).split("\n")[0] });
    console.log(`FAIL ${name}: ${String(e?.message ?? e).split("\n").slice(0, 3).join(" | ")}`);
  }
}
const check = (c, m) => { if (!c) throw new Error(m); };
let FEATURES = null;  // GET /v1/features for ada: { modules: { name: channel } }
const offChecked = new Set();
/** A switched-off screen opened directly: the route guard shows "Not available yet" and nothing links to it. (The API
 * side, 404 for every route of an off module, is tested in services/tests/release and by the sweep walk.) */
async function offScreen(m, slug) {
  const { page } = m;
  await page.goto(`${WEB}/${slug}`);
  await page.getByRole("heading", { name: "Not available yet" }).waitFor({ timeout: 20000 });
  check((await page.locator(`a[href="/${slug}"]`).count()) === 0, `/${slug} is linked on the page while its module is off`);
}

async function member(browser, username) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  const page = await context.newPage();
  page.on("pageerror", (e) => console.log(`  [${username}] page error: ${e.message}`));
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

/** Keycloak sign-in; `beforeAdult` runs while the age question is on screen (the member has not confirmed yet). */
async function signIn(m, beforeAdult) {
  const { page } = m;
  await page.goto(`${WEB}/signin`);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await page.fill("#username", m.username);
  await page.fill("#password", PASSWORD);
  await page.click("#kc-login");
  await page.getByText("One quick check").waitFor({ timeout: 30000 });
  await page.waitForLoadState("networkidle");
  if (beforeAdult) await beforeAdult();
  await page.getByLabel("Date of birth").fill("1990-04-12");
  await page.getByRole("button", { name: "Continue" }).click();
  await page.waitForURL(/\/onboarding|\/home|\/discover/, { timeout: 20000 });
  const steps = [
    ["basics", { display_name: `${m.username} ${RUN}`, bio: "Researcher testing the forms." }],
    ["research", { fields: ["Ecology"], methods: ["Bayesian inference"], topics: ["soil fungi"] }],
    ["goals", { career_stage: "postdoc", goals: ["collaborator"] }],
    ["open", { open_questions: ["How do fungal networks respond to drought?"] }],
  ];
  for (const [s, data] of steps) {
    const r = await apiAs(page, "PUT", "/profile/onboarding", { step: s, data });
    check(r.status < 300, `onboarding ${s}: ${r.status} ${JSON.stringify(r.body)}`);
  }
  m.id = (await apiAs(page, "GET", "/account/me")).body.user_id;
}

/** Open a registry screen, pick the group, fill and submit one create form; the API must answer 2xx. */
async function submit(m, { slug, form, group, values = {}, files = {}, click = [], method = "POST" }) {
  const { page } = m;
  await page.goto(`${WEB}/${slug}`);
  await page.getByRole("heading", { level: 1 }).waitFor({ timeout: 20000 });
  if (group) {
    await page.locator("#group-picker option", { hasText: group }).waitFor({ state: "attached", timeout: 15000 });
    await page.selectOption("#group-picker", { label: group });
  }
  let f = page.getByRole("form", { name: form });
  if (!(await f.isVisible().catch(() => false))) {
    await page.getByRole("button", { name: form, exact: true }).first().click();
    f = page.getByRole("form", { name: form });
  }
  await f.waitFor({ timeout: 15000 });
  for (const [name, v] of Object.entries(values)) {
    const el = f.locator(`[name="${name}"]`);
    if ((await el.count()) > 1 && (await el.first().getAttribute("type")) === "checkbox") {
      // A checkbox group (e.g. CRediT roles): tick each listed value.
      for (const one of String(v).split(",").map((x) => x.trim())) await f.locator(`[name="${name}"][value="${one}"]`).check();
      continue;
    }
    const tag = await el.evaluate((n) => n.tagName);
    if (tag === "SELECT") {
      // Person pickers show names and keep the id as the option value, so match either.
      const opt = el.locator(`option[value="${String(v)}"]`).or(el.locator("option", { hasText: String(v) }));
      await opt.first().waitFor({ state: "attached", timeout: 15000 });
      await el.selectOption(String(v)).catch(() => el.selectOption({ label: String(v) }));
    } else await el.fill(String(v));
  }
  for (const [name, content] of Object.entries(files))
    await f.locator(`[name="${name}"]`).setInputFiles({ name: `${name}.bin`, mimeType: "application/octet-stream", buffer: Buffer.from(content) });
  for (const label of click) await f.getByRole("button", { name: label }).click();
  const resp = page.waitForResponse((r) => r.url().startsWith(API) && r.request().method() === method, { timeout: 30000 });
  await f.locator("button[type=submit]").click();
  const r = await resp;
  const body = await r.text().catch(() => "");
  check(r.status() >= 200 && r.status() < 300, `${method} ${r.url().slice(API.length)} -> ${r.status()} ${body.slice(0, 300)}`);
  return JSON.parse(body || "null");
}

/** Open a group-scoped screen and require every list it loads to answer 2xx. */
async function lists(m, slug, group) {
  const { page } = m;
  const seen = [];
  const on = (r) => { if (r.url().startsWith(API) && r.request().method() === "GET" && !/\/groups$|\/account\/|\/profile\//.test(r.url())) seen.push(r); };
  page.on("response", on);
  await page.goto(`${WEB}/${slug}`);
  await page.locator("#group-picker option", { hasText: group }).waitFor({ state: "attached", timeout: 15000 });
  await page.selectOption("#group-picker", { label: group });
  await page.waitForLoadState("networkidle");
  page.off("response", on);
  const withGroup = seen.filter((r) => r.url().includes("group_id=") || r.url().includes("target_id="));
  check(withGroup.length > 0, "no group-scoped list was requested");
  const bad = seen.filter((r) => r.status() >= 300);
  check(bad.length === 0, bad.map((r) => `${r.status()} ${r.url().slice(API.length)}`).join(", "));
}

const browser = await chromium.launch();
const ada = await member(browser, ADA_U);
const bea = await member(browser, BEA_U);
const cy = await member(browser, CY_U);
const G = { ada: `Ada lab ${RUN}`, solo: `Ada solo ${RUN}`, bea: `Bea lab ${RUN}` };
const st = {};

await step("age gate: a member who has not done the age check cannot create a group (403), then does it", () => signIn(ada, async () => {
  const r = await apiAs(ada.page, "POST", "/groups", { name: "too early" });
  check(r.status === 403 && /age check/.test(r.body?.detail ?? ""), `POST /groups before the age check -> ${r.status} ${JSON.stringify(r.body)}`);
  const t = await ada.page.evaluate(() => document.body.innerText);
  check(!/18|adult/i.test(t), "the sign-in page mentions an age");
}));
FEATURES = (await apiAs(ada.page, "GET", "/features").catch(() => ({ body: null }))).body;
console.log(`  features on for ada: ${Object.keys(FEATURES?.modules ?? {}).sort().join(", ") || "(could not read /v1/features)"}`);
await step("bea and cy sign in and do the age check", async () => { await signIn(bea); await signIn(cy); });
await step("setup: bea connects with ada; bea has a group ada is not in", async () => {
  const r = await apiAs(bea.page, "POST", "/requests", { to_user_id: ada.id, note: "Hello Ada, shall we work together on soils?" });
  check(r.status < 300, `request ${r.status} ${JSON.stringify(r.body)}`);
  const a = await apiAs(ada.page, "POST", `/requests/${r.body.id}/accept`, {});
  check(a.status < 300, `accept ${a.status} ${JSON.stringify(a.body)}`);
  const g = await apiAs(bea.page, "POST", "/groups", { name: G.bea });
  check(g.status < 300, `bea group ${g.status}`);
  st.beaGroup = g.body.id;
});
await step("groups: ada creates a group with bea from Chats & groups", async () => {
  const { page } = ada;
  await page.goto(`${WEB}/chats`);
  await page.getByRole("button", { name: "New group" }).click();
  await page.getByLabel("Group name", { exact: true }).fill(G.ada);
  // scoped to the form: the chat list above also names Bea (its rows are labelled by the person)
  await page.getByRole("form", { name: "New group" }).getByLabel(new RegExp(`${BEA_U} ${RUN}`)).check();
  const resp = page.waitForResponse((r) => r.url() === `${API}/v1/groups` && r.request().method() === "POST");
  await page.getByRole("button", { name: "Create group" }).click();
  const r = await resp;
  check(r.status() === 201, `POST /groups -> ${r.status()}`);
  st.adaGroup = (await r.json()).id;
  const solo = await apiAs(page, "POST", "/groups", { name: G.solo });
  check(solo.status === 201, "solo group");
});
await step("groups: cy asks to join Ada lab, ada approves on the group page", async () => {
  const { page } = cy;
  await page.goto(`${WEB}/chats`);
  check(st.adaGroup, "no group from the step before");
  await page.getByLabel("Invite link or group name").fill(st.adaGroup);  // the old id path still works
  const resp = page.waitForResponse((r) => r.url().endsWith("/join-requests") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Ask to join" }).click();
  check((await resp).status() === 201, "join request not 201");
  await ada.page.goto(`${WEB}/chats/${st.adaGroup}`);
  const ok = ada.page.waitForResponse((r) => r.url().endsWith("/approve") && r.request().method() === "POST");
  await ada.page.getByRole("button", { name: "Approve" }).click();
  check((await ok).status() < 300, "approve not 2xx");
});

const FILE = "agora live forms check " + RUN;
const cases = [
  ["ip-registry: new record (file SHA-256 in the browser)", ada, { slug: "ip-registry", form: "New record", values: { title: `Soil model ${RUN}` }, files: { sha256: FILE } }],
  ["opportunities: share an opportunity", ada, { slug: "opportunities", form: "Share an opportunity", values: { title: `Drought grant ${RUN}`, url: "https://example.org/call" } }],
  ["replicate: new challenge", ada, { slug: "replicate", form: "New challenge", values: { subject_id: "10.1234/soil.2026", title: `Replicate soil result ${RUN}` } }],
  ["ledger: log a contribution", ada, { slug: "ledger", group: G.ada, form: "Log a contribution", values: { subject_id: "paper-1", credit_roles: "Software, Formal analysis" } }],
  ["governance: adopt a charter", ada, { slug: "governance", group: G.ada, form: "Adopt a charter" }],
  ["governance: new proposal (registered action)", ada, { slug: "governance", group: G.ada, form: "New proposal", values: { title: `Buy a microscope ${RUN}` } }],
  ["paper-rooms: start a journal club", ada, { slug: "paper-rooms", form: "Create journal club", values: { group_id: G.ada, name: `Club ${RUN}` } }],
  ["workspaces: create (catalog options, X25519 key made in the browser)", ada, { slug: "workspaces", group: G.ada, form: "Create workspace", click: ["Generate in this browser"] }],
  ["assists: give an assist", ada, { slug: "assists", form: "Give an assist", values: { receiver_id: () => bea.id, text: "Checked my priors and found the bug that blocked the drought model." } }],
  ["neutral-ground: open a session", ada, { slug: "neutral-ground", form: "Open a session", values: { group_a_id: G.ada, group_b_id: () => st.beaGroup } }],
  ["many-hands: propose a study (data schema)", ada, { slug: "many-hands", form: "Propose a study", values: { title: `Drought many labs ${RUN}`, summary: "Same drought protocol in many labs.", protocol: "Water stress for 21 days, then measure." } }],
  ["settle-it: start one (source kind from the API)", ada, { slug: "settle-it", form: "Start one", values: { other_user_id: () => bea.id, topic: "Whether fungal networks buffer drought" } }],
  ["pro-am: post a request (specs, data format)", ada, { slug: "pro-am", form: "Post a request", values: { title: `Night sky photos ${RUN}`, specs: "Photos of the night sky every hour for a week.", region: "CA-ON" } }],
  ["over-my-shoulder: request help (urgency)", ada, { slug: "over-my-shoulder", form: "Request help", values: { instrument: "Confocal microscope", problem: "Laser will not align" } }],
  ["over-my-shoulder: be a helper (PUT)", bea, { slug: "over-my-shoulder", form: "Save helper profile", method: "PUT", values: { skills_text: "Microscopes", instruments: "confocal" } }],
  ["over-my-shoulder: go on call", bea, { slug: "over-my-shoulder", form: "I'm on call", values: { minutes: 30 } }],
  ["outside-ear: set a pen name (PUT)", ada, { slug: "outside-ear", form: "Set pen name", method: "PUT", values: { pen_name: `Heron ${RUN}` } }],
  ["outside-ear: ask (topics)", ada, { slug: "outside-ear", form: "Ask for an outside ear", values: { situation: "My supervisor wants authorship on work they did not do.", topics: "authorship" } }],
  ["traveling-analysis: submit a package (code SHA-256, manifest)", ada, { slug: "traveling-analysis", form: "Submit a package", values: { owner_group_id: () => st.beaGroup, title: `Count by site ${RUN}`, data_ref: "soil-2026" }, files: { code_sha256: FILE } }],
  ["house-exam: create exam", ada, { slug: "house-exam", form: "Create exam", values: { group_id: G.ada, title: `Exam ${RUN}` } }],
  ["score: propose a scoring (metrics, sheet)", ada, { slug: "score", form: "Propose a scoring", values: { model_group_id: G.ada, data_group_id: () => st.beaGroup, title: `Score ${RUN}`, metrics: "accuracy" } }],
  ["outside-testers: create programme (domain, field, finding)", ada, { slug: "outside-testers", form: "Create programme", values: { owner_group_id: G.solo, title: `Bounty ${RUN}`, model_label: "soil-model-1", field: "ecology", finding_definition: "A wrong calculation in an answer.", scope: "Calculations about soil water.", rules: "No personal data.", arbiter_id: () => bea.id } }],
  ["look-then-pay: create listing (file hash, assertions)", ada, { slug: "look-then-pay", form: "Create listing", values: { title: `Soil data ${RUN}`, price_minor: 5000 }, files: { artifact_sha256: FILE } }],
  ["if-we-vanish: create deposit (encrypted in the browser)", ada, { slug: "if-we-vanish", form: "Create deposit", values: { title: `Model weights ${RUN}`, ciphertext_location: "https://example.org/deposit.enc", release_agents: () => `${bea.id}, ${cy.id}` }, files: { artifact_sha256: FILE } }],
  ["favor-loops: add an offer", ada, { slug: "favor-loops", form: "Add an offer or ask", values: { title: `Proofread a methods section ${RUN}` } }],
  ["anomaly-drawer: file an anomaly", ada, { slug: "anomaly-drawer", form: "File an anomaly", values: { system: "Arabidopsis roots", method: "Confocal imaging of root hairs", conditions: "Drought for 10 days at 22 C", expected: "Shorter root hairs under drought", observed: "Root hairs grew twice as long under drought" } }],
  ["cold-read: submit an abstract", ada, { slug: "cold-read", form: "Submit for a cold read", values: { title: `Soil ${RUN}`, abstract: "We measured how quickly soil microbes recover after a drought in three grassland sites. Recovery took weeks rather than days, and the slowest communities were the ones that had been most diverse before. This suggests diversity alone does not guarantee resilience." } }],
  ["missing-piece: post a missing piece", ada, { slug: "missing-piece", form: "Post a missing piece", values: { title: `Need a crystallographer ${RUN}` } }],
  ["payments: new split plan", ada, { slug: "payments", group: G.ada, form: "New split plan", values: { monthly_amount_minor: 2000 } }],
];
const MODULE = { "ip-registry": "ipregistry", opportunities: "missingpiece", replicate: "missingpiece", ledger: "ledger",
  governance: "governance", "paper-rooms": "paperrooms", workspaces: "workspaces", assists: "assists", "neutral-ground": "neutralground",
  "many-hands": "manyhands", "settle-it": "settleit", "pro-am": "proam", "over-my-shoulder": "overmyshoulder", "outside-ear": "outsideear",
  "traveling-analysis": "travelinganalysis", "house-exam": "houseexam", score: "score", "outside-testers": "outsidetesters",
  "look-then-pay": "lookthenpay", "if-we-vanish": "ifwevanish", "favor-loops": "favorloops", "anomaly-drawer": "anomaly",
  "cold-read": "coldread", "missing-piece": "missingpiece", payments: "payments", "near-miss": "nearmiss", publishing: "publishing",
  "making-of": "makingof", "signed-skills": "signedskills" };
const isOn = (slug) => !!FEATURES?.modules?.[MODULE[slug]];
const skipped = [];
async function offOrRun(name, slug, run) {
  if (isOn(slug)) return step(name, run);
  skipped.push(name);
  console.log(`OFF  ${name} (module ${MODULE[slug]} is switched off on this server)`);
  if (offChecked.has(slug)) return;
  offChecked.add(slug);
  await step(`${slug}: hidden while ${MODULE[slug]} is off ("Not available yet", not linked)`, () => offScreen(ada, slug));
}
for (const [name, who, spec] of cases) {
  const values = Object.fromEntries(Object.entries(spec.values ?? {}).map(([k, v]) => [k, typeof v === "function" ? v() : v]));
  await offOrRun(name, spec.slug, () => submit(who, { ...spec, values }));
}
for (const slug of ["near-miss", "publishing", "making-of", "signed-skills"])
  await offOrRun(`${slug}: group lists load (group_id / target query)`, slug, () => lists(ada, slug, G.ada));

await browser.close();
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} passed; ${skipped.length} form checks not run because their module is off`);
for (const f of failed) console.log(`  FAIL ${f.name}: ${f.why}`);
process.exit(failed.length);
