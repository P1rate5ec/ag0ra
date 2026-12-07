/** Mock of the feed-link and anomaly-match routes (services/agora/modules/account/feedlink.py, anomaly/router.py). */
type Obj = Record<string, unknown>;
type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });

interface MockState { feedLinked: boolean; matches: Obj[] }
const fresh = (): MockState => ({
  feedLinked: false,
  matches: [{ match_id: "am_1", my_entry_id: "an_1", my_consent: null, status: "pending", message: "Someone else has logged a similar anomaly.", other_consented: true }],
});
let st = fresh();
export function resetFeedlink(): void {
  st = fresh();
}
const view = (m: Obj): Obj => {
  const rest = { ...m };
  delete rest.other_consented;
  return m.status === "introduced" ? { ...rest, introduction: { handle: "h_7f3a", persona: "Curious Heron", their_seal: null, note: "Nothing has been sent." } } : rest;
};

export function feedlinkMock(method: string, path: string, _body: unknown, _me: string): Res {
  void _me;
  const b = (_body ?? {}) as Obj;
  if (path === "/account/feed/link") {
    if (method === "GET") return ok({ linked: st.feedLinked, account_id: st.feedLinked ? "m_u_ada" : null, status: st.feedLinked ? "ok" : "not_linked" });
    if (method === "POST") {
      st.feedLinked = true; // the mock "authorize" step approves immediately
      return ok({ authorize_url: "/?feed=linked", expires_in: 600 });
    }
  }
  if (path === "/anomaly/matches" && method === "GET") return ok(st.matches.map(view));
  const m = /^\/anomaly\/matches\/([^/]+)\/(consent|connect-data)$/.exec(path);
  if (m && method === "POST") {
    const x = st.matches.find((y) => y.match_id === m[1]);
    if (!x) return err(404, "match not found");
    if (m[2] === "consent") {
      x.my_consent = Boolean(b.consent);
      if (x.my_consent && x.other_consented) x.status = "introduced";
      return ok(view(x));
    }
    if (x.status !== "introduced") return err(409, "both sides must consent first");
    return ok({ connect_request: { to_user_id: "u_grace", message: "We both logged a similar unexplained result in the Anomaly Drawer." } });
  }
  return { hit: false };
}
