// Live walk of Home's social actions in a real browser against the REAL Agora API and the REAL feed engine:
// photo post with ALT text (metadata must be gone), content warning, audience, like / repost / save that survive a
// reload, a refused action rolling back with a message, an inline reply shown in the conversation page, the Saved
// tab, deleting your own post, and 44x44 touch targets on a 390x844 phone. Not part of `npm test`.
//
// Two ways to sign in:
//   local:    AGORA_LIVE_DEV_USERS="u_a,u_b"  (API with AGORA_DEV_AUTH=true, both users feed-linked)
//   deployed: AGORA_LIVE_KC_USERS="tester1:pw,tester2:pw" plus AGORA_LIVE_KEYCLOAK_URL (members already onboarded
//             and feed-linked)
// Also: AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL, AGORA_LIVE_WEB_SHOTS (screenshots, deviceScaleFactor 2) and, in
// the local harness only, AGORA_LIVE_MASTODON_EDGE (the feed engine's https://localhost served on plain http).
// Each step prints PASS/FAIL; the exit code is the number of failed steps.
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";
import { deflateSync } from "node:zlib";

const require = createRequire(import.meta.url);
const env = process.env;
const WEB = env.AGORA_LIVE_WEB_URL;
const API = env.AGORA_LIVE_API_URL;
const KC = env.AGORA_LIVE_KEYCLOAK_URL;
const MEDGE = env.AGORA_LIVE_MASTODON_EDGE;
const SHOTS = env.AGORA_LIVE_WEB_SHOTS || "/tmp/agora-home-social";
const DEV = (env.AGORA_LIVE_DEV_USERS || "").split(",").filter(Boolean);
const KCU = (env.AGORA_LIVE_KC_USERS || "").split(",").filter(Boolean).map((x) => x.split(":"));
if (!(WEB && API && (DEV.length >= 2 || (KCU.length >= 2 && KC)))) {
  console.log("SKIP: needs AGORA_LIVE_WEB_URL, AGORA_LIVE_API_URL and two members (see the header)");
  process.exit(0);
}
const { chromium } = require("playwright");
mkdirSync(SHOTS, { recursive: true });
let failed = 0;
const open = {};  // members whose pages get a screenshot when a step fails
async function step(name, fn) {
  try {
    await fn();
    console.log(`PASS ${name}`);
  } catch (e) {
    failed += 1;
    console.log(`FAIL ${name}: ${(e && e.message ? e.message : String(e)).split("\n")[0]}`);
    const slug = name.replace(/[^a-z0-9]+/gi, "-").slice(0, 40);
    for (const [who, m] of Object.entries(open)) await m.page.screenshot({ path: `${SHOTS}/FAIL-${slug}-${who}.png`, fullPage: true }).catch(() => undefined);
  }
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg);
}
const shot = (page, name) => page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: true });
const RUN = Date.now().toString(36);

/** A small PNG with a tEXt chunk naming a "secret" place, to prove the upload path strips metadata. */
function pngWithSecret() {
  const crcTable = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = (buf) => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (type, data) => {
    const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
    const td = Buffer.concat([Buffer.from(type), data]);
    const c = Buffer.alloc(4); c.writeUInt32BE(crc(td));
    return Buffer.concat([len, td, c]);
  };
  const w = 120, h = 80;
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const rows = [];
  for (let y = 0; y < h; y++) {
    rows.push(0);
    for (let x = 0; x < w; x++) rows.push(187, 154 - (y % 40), 247 - (x % 60));  // Dusk purple gradient
  }
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr),
    chunk("tEXt", Buffer.from("Location\0SecretLabBasement")), chunk("IDAT", deflateSync(Buffer.from(rows))), chunk("IEND", Buffer.alloc(0))]);
}

async function member(browser, i, viewport = { width: 1280, height: 900 }) {
  const context = await browser.newContext({ viewport, deviceScaleFactor: 2 });
  if (MEDGE) {
    await context.route(/^https:\/\/localhost(?=\/|$)/, async (route) => {
      const resp = await route.fetch({ url: route.request().url().replace(/^https:\/\/localhost/, MEDGE) });
      await route.fulfill({ response: resp });
    });
  }
  const page = await context.newPage();
  if (DEV.length) {
    const uid = DEV[i];
    await context.addInitScript((u) => {
      window.sessionStorage.setItem("agora.session", JSON.stringify({ accessToken: `dev:${u}`, kind: "dev", userId: u }));
    }, uid);
    await page.goto(`${WEB}/home`);
    return { context, page, token: `dev:${uid}` };
  }
  const [username, password] = KCU[i];
  await page.goto(`${WEB}/signin`);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.waitForURL((u) => u.href.startsWith(KC), { timeout: 20000 });
  await page.fill("#username", username);
  await page.fill("#password", password);
  await page.click("#kc-login");
  await page.waitForURL(/\/home|\/onboarding/, { timeout: 30000 });
  await page.goto(`${WEB}/home`);
  const token = await page.evaluate(() => JSON.parse(window.sessionStorage.getItem("agora.session") || "{}").accessToken);
  return { context, page, token };
}

async function api(m, method, path, body) {
  const r = await fetch(`${API}/v1${path}`, { method, headers: { Authorization: `Bearer ${m.token}`, "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, json: await r.json().catch(() => null) };
}

const browser = await chromium.launch();
const ada = await member(browser, 0);
const lin = await member(browser, 1);
Object.assign(open, { ada, lin });
const adaMe = (await api(ada, "GET", "/account/me")).json;
const linMe = (await api(lin, "GET", "/account/me")).json;
const postText = `Gel image from today's run ${RUN}`;
const CW = `unpublished results ${RUN}`;
const findPost = (page, text) => page.locator("article").filter({ hasText: text }).first();

await step("Ada follows Lin (so Lin's posts reach her Following timeline)", async () => {
  const r = await api(ada, "POST", `/feed/follow/${linMe.id ?? linMe.user_id}`);
  assert(r.status === 200, `follow returned ${r.status}`);
});

await step("Lin posts a photo with ALT text, a content warning, to the public", async () => {
  const { page } = lin;
  await page.getByLabel("Your post").waitFor({ timeout: 20000 });
  await page.getByLabel("Your post").fill(postText);
  await page.getByLabel("Add photo").setInputFiles({ name: "IMG_home_location.png", mimeType: "image/png", buffer: pngWithSecret() });
  const postBtn = page.getByRole("button", { name: "Post", exact: true });
  assert(await postBtn.isDisabled(), "Post must stay disabled until the photo is described");
  await page.getByLabel("Describe photo 1 (ALT text, required)").fill("A purple gradient test card");
  await page.getByRole("button", { name: "Content warning" }).click();
  await page.getByLabel("Warning shown before the post").fill(CW);
  await shot(page, "01-composer-photo-alt-cw");
  await postBtn.click();
  await page.getByText("Posted to your feed.").waitFor({ timeout: 30000 });
});

let statusId = null;
await step("the stored photo has no metadata and keeps its ALT text", async () => {
  const { page } = lin;
  const card = findPost(page, CW);
  await card.waitFor({ timeout: 30000 });
  const href = await card.locator("a.post-time").getAttribute("href");
  statusId = decodeURIComponent(href.split("/").pop());
  const th = await api(lin, "GET", `/feed/posts/${encodeURIComponent(statusId)}`);
  const m = th.json?.status?.media?.[0];
  assert(m && m.description === "A purple gradient test card", "ALT text missing on the stored photo");
  const fileUrl = MEDGE ? m.url.replace(/^https:\/\/localhost/, MEDGE) : m.url;
  const bytes = Buffer.from(await (await fetch(fileUrl)).arrayBuffer());
  assert(bytes.length > 0, "photo not served");
  assert(!bytes.includes(Buffer.from("SecretLabBasement")), "the photo still carries the location text");
});

await step("Ada sees the post folded behind its warning, opens it and sees the photo", async () => {
  const { page } = ada;
  await page.reload();
  const card = findPost(page, CW);
  await card.waitFor({ timeout: 30000 });
  assert(!(await card.getByText(postText).isVisible()), "body visible before opening the warning");
  await card.getByRole("button", { name: "Show post" }).click();
  await card.getByRole("img", { name: "A purple gradient test card" }).waitFor({ timeout: 15000 });
  const img = card.getByRole("img", { name: "A purple gradient test card" });
  let loaded = false;
  for (let i = 0; i < 30 && !loaded; i++) {  // the engine makes the preview in the background
    loaded = await img.evaluate((el) => el.complete && el.naturalWidth > 0);
    if (!loaded) await page.waitForTimeout(1000);
  }
  assert(loaded, "the photo did not load in the browser (CSP or media host)");
  await shot(page, "02-ada-home-cw-open-photo");
});

await step("Ada likes, reposts and saves; all three survive a reload", async () => {
  const { page } = ada;
  let card = findPost(page, CW);
  await card.getByRole("button", { name: /^Like \d+$/ }).click();
  await card.getByRole("button", { name: /^Liked 1$/ }).waitFor();
  await card.getByRole("button", { name: /^Repost \d+$/ }).click();
  await card.getByRole("button", { name: /^Reposted 1$/ }).waitFor();
  await card.getByRole("button", { name: "Save", exact: true }).click();
  await card.getByRole("button", { name: "Saved", exact: true }).waitFor();
  await page.waitForTimeout(500);
  await page.reload();
  card = findPost(page, CW);
  await card.waitFor({ timeout: 30000 });
  for (const name of [/^Liked 1$/, /^Reposted 1$/, /^Saved$/]) {
    const b = card.getByRole("button", { name });
    await b.waitFor({ timeout: 10000 });
    assert((await b.getAttribute("aria-pressed")) === "true", `${name} not pressed after reload`);
  }
  await shot(page, "03-ada-after-reload-liked-reposted-saved");
});

await step("a refused action rolls back and says so", async () => {
  const { page, context } = ada;
  await context.route(`${API}/v1/feed/posts/*/like`, (route) => route.fulfill({ status: 503, contentType: "application/json", body: '{"detail":"temporarily unavailable"}' }));
  const card = findPost(page, CW);
  await card.getByRole("button", { name: /^Liked 1$/ }).click();
  await card.getByRole("alert").filter({ hasText: "Could not update the like." }).waitFor({ timeout: 10000 });
  assert((await card.getByRole("button", { name: /^Liked 1$/ }).getAttribute("aria-pressed")) === "true", "did not roll back");
  await shot(page, "04-ada-like-refused-rolled-back");
  await context.unroute(`${API}/v1/feed/posts/*/like`);
});

await step("Ada replies inline; the reply shows on the conversation page for both", async () => {
  const { page } = ada;
  const card = findPost(page, CW);
  await card.getByRole("button", { name: /^Reply \d+$/ }).click();
  await card.getByLabel("Your reply").fill(`Which buffer did you use? ${RUN}`);
  await card.getByRole("button", { name: "Reply", exact: true }).click();
  await card.getByRole("button", { name: /^Reply 1$/ }).waitFor({ timeout: 20000 });
  await lin.page.goto(`${WEB}/home/post/${encodeURIComponent(statusId)}`);
  await lin.page.getByRole("region", { name: "Replies" }).getByText(`Which buffer did you use? ${RUN}`).waitFor({ timeout: 30000 });
  await shot(lin.page, "05-lin-conversation-with-reply");
});

await step("Saved tab lists the post for Ada only", async () => {
  await ada.page.getByRole("tab", { name: "Saved" }).click();
  await findPost(ada.page, CW).waitFor({ timeout: 20000 });
  await shot(ada.page, "06-ada-saved-tab");
  const linSaved = await api(lin, "GET", "/feed/bookmarks");
  assert(!(linSaved.json?.items ?? []).some((s) => s.id === statusId), "Lin can see Ada's saved post");
});

await step("followers-only post cannot be reposted, and the audience shows on the card", async () => {
  const r = await api(lin, "POST", "/feed/posts", { text: `followers only note ${RUN}`, visibility: "private" });
  assert(r.status === 201, `post returned ${r.status}`);
  await ada.page.getByRole("tab", { name: "Following" }).click();
  await ada.page.reload();
  const card = findPost(ada.page, `followers only note ${RUN}`);
  await card.waitFor({ timeout: 30000 });
  assert(await card.locator(".tag", { hasText: "Followers only" }).isVisible(), "no audience tag");
  assert(await card.getByRole("button", { name: /^Repost/ }).isDisabled(), "repost offered on a followers-only post");
  const rr = await api(ada, "POST", `/feed/posts/${r.json.status_id}/repost`);
  assert(rr.status === 400, `API allowed the repost (${rr.status})`);
});

await step("on a 390x844 phone every post action is at least 44x44 and nothing is clipped", async () => {
  const phone = await member(browser, 0, { width: 390, height: 844 });
  const card = findPost(phone.page, CW);
  await card.waitFor({ timeout: 30000 });
  const boxes = await card.locator(".post-acts .act").evaluateAll((els) => els.map((e) => {
    const r = e.getBoundingClientRect();
    return { t: e.textContent.trim(), w: r.width, h: r.height, right: r.right };
  }));
  const small = boxes.filter((b) => b.w < 44 || b.h < 44);
  assert(small.length === 0, `small targets: ${JSON.stringify(small)}`);
  assert(boxes.every((b) => b.right <= 390), "an action is cut off at the right edge");
  await shot(phone.page, "07-phone-390-home");
  await phone.context.close();
});

await step("Lin deletes her post (asked first); it is gone for Ada", async () => {
  const { page } = lin;
  await page.goto(`${WEB}/home`);
  const card = findPost(page, CW);
  await card.waitFor({ timeout: 30000 });
  await card.getByRole("button", { name: "Delete" }).click();
  await card.getByText("Delete this post for everyone?").waitFor();
  await card.getByRole("button", { name: "Delete" }).last().click();
  await card.waitFor({ state: "detached", timeout: 20000 });
  const r = await api(ada, "GET", `/feed/posts/${encodeURIComponent(statusId)}`);
  assert(r.status === 404, `post still readable (${r.status})`);
});

await step("no engine names on any Home screen", async () => {
  for (const m of [ada, lin]) {
    const html = (await m.page.content()).toLowerCase();
    for (const bad of ["mastodon", "zulip"]) assert(!html.includes(bad), `found "${bad}"`);
  }
});

writeFileSync(`${SHOTS}/members.json`, JSON.stringify({ ada: adaMe?.display_name, lin: linMe?.display_name }));
await browser.close();
console.log(failed ? `${failed} step(s) failed` : "all steps passed");
process.exit(failed);
