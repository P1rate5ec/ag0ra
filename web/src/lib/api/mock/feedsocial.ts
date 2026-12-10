/** Mock of the Home interaction routes (services/agora/modules/feed/router.py: likes, reposts, bookmarks, replies,
 * threads, photos). Works on the shared mock timeline so a like shows on Home and in the thread alike. */
import type { FeedMedia, FeedPrefs, FeedStatus } from "../feed";

type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });
const miss: Res = { hit: false };

type Prefs = Pick<FeedPrefs, "home_default" | "personalize" | "learn_from_activity" | "recommendable">;
interface St {
  bookmarks: string[]; media: Record<string, FeedMedia>; extra: FeedStatus[]; failNext: string | null;
  prefs: Prefs; signals: Record<string, "less" | "more">; ranker: "classic" | "personal";
}
const fresh = (): St => ({ bookmarks: [], media: {}, extra: [], failNext: null, signals: {}, ranker: "personal",
  prefs: { home_default: "following", personalize: true, learn_from_activity: false, recommendable: true } });
let st = fresh();
export function resetFeedSocial(): void {
  st = fresh();
}
/** Tests: make the next interaction of this kind fail (like, repost, bookmark, reply, media, post). */
export function failNextFeedAction(kind: string | null): void {
  st.failNext = kind;
}
/** Tests: which ranker the mock server runs ("classic" = no explanations, as on a server without the switch). */
export function setMockRanker(ranker: "classic" | "personal"): void {
  st.ranker = ranker;
}
function failing(kind: string): boolean {
  if (st.failNext !== kind) return false;
  st.failNext = null;
  return true;
}

const ORDER = ["public", "unlisted", "private", "direct"] as const;

export function feedSocialMock(lists: { timeline: FeedStatus[]; forYou: FeedStatus[] }, method: string, path: string,
  body: unknown, me: string, author: { user_id: string; display_name: string }): Res {
  const all = () => [...lists.timeline, ...lists.forYou, ...st.extra];
  const find = (id: string) => all().filter((s) => s.id === id);
  const view = (s: FeedStatus): FeedStatus => ({ ...s, bookmarked: st.bookmarks.includes(s.id), mine: s.account_id === `m_${me}`,
    replies: all().filter((x) => x.in_reply_to_id === s.id && x.id !== s.id).length + (s.replies ?? 0) });
  const state = (s: FeedStatus) => ({ status_id: s.id, favourited: !!s.favourited, reblogged: !!s.reblogged,
    bookmarked: st.bookmarks.includes(s.id), favourites: s.favourites ?? 0, reblogs: s.reblogs ?? 0, replies: s.replies ?? 0 });
  const b = (body ?? {}) as Record<string, unknown>;

  // ---- For you (services/agora/modules/feed/foryou/routes.py)
  const prefsView = (): FeedPrefs => {
    const kinds = Object.values(st.signals);
    return { ...st.prefs, recommendable_locked: false, ranker: st.ranker,
      signals: { less: kinds.filter((k) => k === "less").length, more: kinds.filter((k) => k === "more").length, liked: 0, saved: 0 } };
  };
  if (path === "/feed/for-you" && (method === "GET" || method === "POST")) {
    const seen = new Set(((b.seen as string[]) ?? []));
    let items = lists.forYou.filter((s) => st.signals[s.id] !== "less");
    if (st.ranker === "classic") items = items.map((s) => ({ ...s, why: undefined }));
    else if (!st.prefs.personalize) {
      items = items.map((s) => (s.why ? { ...s, why: { ...s.why, lead: s.in_network ? "following" as const : "recent" as const,
        reasons: s.why.reasons.filter((r) => !["answers", "asks", "match", "topic", "taste", "field"].includes(r.code)) } } : s));
    }
    items = [...items.filter((s) => !seen.has(s.id)), ...items.filter((s) => seen.has(s.id))];  // seen posts sink
    return ok({ items: items.map(view), feed_linked: true, ranker: st.ranker,
      ...(st.ranker === "personal" ? { personalized: st.prefs.personalize, cold_start: false } : {}) });
  }
  if (path === "/feed/for-you/about" && method === "GET") {
    const w: [string, number][] = [["answers", 2], ["asks", 1], ["match", 1.2], ["topic", 3], ["taste", 2], ["follow", 1.2], ["tie", 1],
      ["field", 0.6], ["fresh", 1.5], ["discussion", 0.8]];
    return ok({ mode: st.ranker, signals: w.map(([code, weight]) => ({ code, name: code, description: "", weight })),
      adjustments: ["out_of_network", "author_repeat", "redundancy", "seen", "less"].map((code) => ({ code, description: "" })),
      never_used: ["what you look at or how long (no view, click or dwell tracking)"] });
  }
  if (path === "/feed/preferences" && method === "GET") return ok(prefsView());
  if (path === "/feed/preferences" && method === "PUT") {
    if (failing("preferences")) return err(500, "Agora had a problem on its side. Try again in a moment.");
    for (const k of ["home_default", "personalize", "learn_from_activity", "recommendable"] as const) {
      if (b[k] !== undefined && b[k] !== null) (st.prefs as Record<string, unknown>)[k] = b[k];
    }
    return ok(prefsView());
  }
  if (path === "/feed/signals" && method === "DELETE") {
    const deleted = Object.keys(st.signals).length;
    st.signals = {};
    return ok({ deleted });
  }
  const fb = /^\/feed\/posts\/([^/]+)\/feedback$/.exec(path);
  if (fb) {
    const id = decodeURIComponent(fb[1]!);
    if (failing("feedback")) return err(500, "Agora had a problem on its side. Try again in a moment.");
    if (!find(id).length) return err(404, "post not found");
    if (method === "DELETE") { delete st.signals[id]; return ok({ status_id: id, feedback: null }); }
    if (b.kind !== "less" && b.kind !== "more") return err(422, "kind must be 'less' or 'more'");
    st.signals[id] = b.kind;
    return ok({ status_id: id, feedback: b.kind });
  }
  if (path === "/feed/bookmarks" && method === "GET") {
    const items = st.bookmarks.map((id) => find(id)[0]).filter((s): s is FeedStatus => !!s).reverse().map(view);
    return ok({ items, feed_linked: true });
  }
  if (path === "/feed/media" && method === "POST") {
    if (failing("media")) return err(400, "that file is not a photo Agora can read");
    const alt = String(b.alt ?? "").trim();
    if (!alt) return err(400, "describe the photo (ALT text) so people using screen readers can follow");
    const id = `md_${Object.keys(st.media).length + 1}`;
    st.media[id] = { id, type: "image", url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=", preview_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=", description: alt };
    return ok({ ...st.media[id], processing: false });
  }
  const m = /^\/feed\/posts\/([^/]+)(?:\/(like|repost|bookmark|replies))?$/.exec(path);
  if (!m) return miss;
  const [, id, verb] = m;
  const targets = find(id!);
  if (!verb && method === "GET") {
    const s = targets[0];
    if (!s) return err(404, "post not found");
    const ancestors: FeedStatus[] = [];
    let p = s.in_reply_to_id ? find(s.in_reply_to_id)[0] : undefined;
    while (p) { ancestors.unshift(view(p)); p = p.in_reply_to_id ? find(p.in_reply_to_id)[0] : undefined; }
    const descendants: FeedStatus[] = [];
    const todo = [s.id];
    while (todo.length) {
      const pid = todo.shift();
      for (const x of st.extra) if (x.in_reply_to_id === pid) { descendants.push(view(x)); todo.push(x.id); }
    }
    return ok({ status: view(s), ancestors, descendants });
  }
  if (!verb && method === "DELETE") {
    const s = targets[0];
    if (!s) return err(404, "post not found");
    if (s.account_id !== `m_${me}`) return err(403, "you can only delete your own posts");
    lists.timeline.splice(0, lists.timeline.length, ...lists.timeline.filter((x) => x.id !== id));
    st.extra = st.extra.filter((x) => x.id !== id);
    return ok({ deleted: true });
  }
  if (!targets.length) return err(404, "post not found");
  if (verb === "replies" && method === "POST") {
    if (failing("reply")) return err(400, "Agora had a problem on its side. Try again in a moment.");
    const parent = targets[0]!;
    const want = (b.visibility as FeedStatus["visibility"]) ?? "public";
    const vis = ORDER[Math.max(ORDER.indexOf(want), ORDER.indexOf(parent.visibility ?? "public"))];
    const nid = `s_reply${st.extra.length + 1}`;
    st.extra.push({ id: nid, account_id: `m_${me}`, text: String(b.text ?? ""), created_at: new Date().toISOString(), replies: 0,
      reblogs: 0, favourites: 0, url: null, author, in_reply_to_id: parent.id, visibility: vis,
      spoiler_text: String(b.spoiler_text ?? ""), media: ((b.media_ids as string[]) ?? []).map((x) => st.media[x]!).filter(Boolean) });
    for (const t of targets) t.replies = (t.replies ?? 0) + 1;
    return ok({ status_id: nid, visibility: vis, in_reply_to: parent.id });
  }
  const on = method === "POST";
  if (verb === "like") {
    if (failing("like")) return err(500, "Agora had a problem on its side. Try again in a moment.");
    for (const t of targets) { if (!!t.favourited !== on) t.favourites = Math.max(0, (t.favourites ?? 0) + (on ? 1 : -1)); t.favourited = on; }
    return ok(state(targets[0]!));
  }
  if (verb === "repost") {
    if (failing("repost")) return err(500, "Agora had a problem on its side. Try again in a moment.");
    if (on && (targets[0]!.visibility ?? "public") !== "public" && targets[0]!.visibility !== "unlisted") return err(400, "only public posts can be reposted");
    for (const t of targets) { if (!!t.reblogged !== on) t.reblogs = Math.max(0, (t.reblogs ?? 0) + (on ? 1 : -1)); t.reblogged = on; }
    return ok(state(targets[0]!));
  }
  if (verb === "bookmark") {
    if (failing("bookmark")) return err(500, "Agora had a problem on its side. Try again in a moment.");
    st.bookmarks = st.bookmarks.filter((x) => x !== id);
    if (on) st.bookmarks.push(id!);
    return ok(state(targets[0]!));
  }
  return miss;
}

/** POST /feed/posts with photos, content warning and audience. */
export function mockCompose(timeline: FeedStatus[], body: unknown, me: string, author: { user_id: string; display_name: string }): { status_id: string; visibility: string; status: FeedStatus } {
  const b = (body ?? {}) as Record<string, unknown>;
  if (failing("post")) throw Object.assign(new Error("Agora had a problem on its side. Try again in a moment."), { status: 500 });
  const id = `s_new${timeline.length + 1}`;
  const visibility = (b.visibility as string) ?? "public";
  timeline.unshift({ id, account_id: `m_${me}`, text: String(b.text ?? ""), created_at: new Date().toISOString(), replies: 0,
    reblogs: 0, favourites: 0, url: null, author, visibility: visibility as FeedStatus["visibility"], mine: true,
    spoiler_text: String(b.spoiler_text ?? ""), media: ((b.media_ids as string[]) ?? []).map((x) => st.media[x]!).filter(Boolean) });
  return { status_id: id, visibility, status: { ...timeline[0]! } };
}
