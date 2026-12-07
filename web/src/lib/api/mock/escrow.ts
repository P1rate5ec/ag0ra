/** In-memory mock of the escrow deal routes used by the Deal Card. No money moves (none does in the real API either). */
type Obj = Record<string, unknown>;
type M = { id: string; position: number; amount_minor: number; description: string; condition: string; deadline: null; state: string };
type D = Obj & { id: string; state: string; milestones: M[]; buyer_id: string; seller_id: string };
const NOTICE = "Agora never holds or moves funds. Cards: payment on acceptance (the processor holds the money in the seller's own account; this is not escrow). This is not legal, tax or financial advice.";

function seed(): D[] {
  return [{
    id: "deal_1", state: "proposed", title: "Re-analyse the soil core dataset", description: "Mixed-effects re-analysis with code.",
    purpose: "analysis", rail: "card", currency: "USD", total_minor: 120000, fee_bps: 300, buyer_id: "u_ada", seller_id: "u_grace",
    buyer_signed: false, seller_signed: true, dispute_id: null, arbiter: { user_id: "u_lin", status: "accepted" },
    card: { deliverable: "R notebook + report reproducing Table 2", check: { kind: "buyer_accepts" }, licence: { terms: "CC-BY-4.0 for the code", ipregistry_record_ids: [] }, review_window_hours: 72, grace_hours: 24, expertise: ["R", "lme4"] },
    milestones: [
      { id: "ms_1", position: 0, amount_minor: 40000, description: "Data cleaning", condition: "both_sign_off", deadline: null, state: "pending" },
      { id: "ms_2", position: 1, amount_minor: 80000, description: "Final analysis", condition: "both_sign_off", deadline: null, state: "pending" },
    ],
  }];
}
let deals = seed();
export function resetEscrow(): void {
  deals = seed();
}
const view = (d: D, me: string) => ({ ...d, your_role: d.buyer_id === me ? "buyer" : d.seller_id === me ? "seller" : "arbiter", notice: NOTICE });

export function escrowMock(method: string, path: string, body: unknown, me: string): { hit: boolean; out?: unknown; status?: number; error?: string } {
  if (!path.startsWith("/escrow/")) return { hit: false };
  const b = (body ?? {}) as Obj;
  if (method === "GET" && path === "/escrow/deals") return { hit: true, out: deals.map((d) => ({ id: d.id, title: d.title, state: d.state, total_minor: d.total_minor, currency: d.currency, rail: d.rail, buyer_id: d.buyer_id, seller_id: d.seller_id })) };
  if (method === "POST" && path === "/escrow/deals") {
    const ms = ((b.milestones as Obj[]) ?? []).map((m, i) => ({ id: `ms_${Date.now()}_${i}`, position: i, amount_minor: Number(m.amount_minor), description: String(m.description ?? ""), condition: "both_sign_off", deadline: null, state: "pending" }));
    const d: D = { id: `deal_${Date.now()}`, state: "draft", title: String(b.title), description: String(b.description ?? ""), rail: String(b.rail ?? "card"), currency: String(b.currency ?? "USD"),
      total_minor: ms.reduce((s, m) => s + m.amount_minor, 0), fee_bps: 300, buyer_id: me, seller_id: String(b.seller_id), buyer_signed: false, seller_signed: false,
      arbiter: b.arbiter_id ? { user_id: String(b.arbiter_id), status: "nominated" } : null, network: b.rail === "crypto" ? "regtest" : null, card: (b.card as Obj) ?? null, milestones: ms };
    deals.unshift(d);
    return { hit: true, out: view(d, me) };
  }
  const m = /^\/escrow\/deals\/([^/]+)(?:\/(.*))?$/.exec(path);
  if (!m) return { hit: false };
  const d = deals.find((x) => x.id === m[1]);
  if (!d) return { hit: true, status: 404, error: "deal not found" };
  const sub = m[2] ?? "";
  const role = d.buyer_id === me ? "buyer" : d.seller_id === me ? "seller" : null;
  if (!role && (d.arbiter as { user_id?: string } | null)?.user_id !== me) return { hit: true, status: 404, error: "deal not found" };
  const step = (to: string) => { d.state = to; return { hit: true, out: view(d, me) }; };
  if (method === "GET" && !sub) return { hit: true, out: view(d, me) };
  if (method === "GET" && sub === "audit") return { hit: true, out: [{ action: "create", from: "", to: "draft", actor_id: d.buyer_id }] };
  if (method !== "POST") return { hit: false };
  if (sub === "propose") return step("proposed");
  if (sub === "cancel") return ["draft", "proposed", "accepted"].includes(d.state) ? step("cancelled") : { hit: true, status: 409, error: "cannot cancel after funding" };
  if (sub === "sign") {
    if (role) d[`${role}_signed`] = true;
    return d.buyer_signed && d.seller_signed ? step("accepted") : { hit: true, out: view(d, me) };
  }
  if (sub === "fund") {
    if (role !== "buyer") return { hit: true, status: 403, error: "only the buyer funds" };
    if (d.rail === "crypto") return { hit: true, out: { deal_id: d.id, state: d.state, rail: "crypto", amount_minor: d.total_minor, currency: "BTC", address: d.address } };
    d.state = "funded";  // the mock partner confirms at once
    return { hit: true, out: { deal_id: d.id, state: d.state, rail: "card", amount_minor: d.total_minor, currency: d.currency, checkout_url: `https://checkout.example.invalid/${d.id}` } };
  }
  if (sub === "pubkey") {
    if (!role) return { hit: true, status: 404, error: "deal not found" };
    const keys = (d.pubkeys ?? { buyer: null, seller: null, arbiter: null }) as Record<string, unknown>;
    keys[role] = String(b.pubkey);
    d.pubkeys = keys;
    if (keys.buyer && keys.seller && keys.arbiter) d.address = "bcrt1qmockescrowaddress0000000000000000000000000000000000";
    return { hit: true, out: view(d, me) };
  }
  if (sub === "seller-account") return { hit: true, out: { deal_id: d.id, account: "acct_mock", onboarding_url: "https://connect.example.invalid/onboard" } };
  if (sub === "check-funding") return d.address ? step("funded") : { hit: true, status: 400, error: "no escrow address for this deal" };
  if (sub === "arbiter/respond") {
    const arb = d.arbiter as { user_id: string; status: string } | null;
    if (!arb || arb.user_id !== me) return { hit: true, status: 404, error: "deal not found" };
    arb.status = b.accept ? "accepted" : "declined";
    if (b.pubkey) d.pubkeys = { ...((d.pubkeys as object) ?? {}), arbiter: String(b.pubkey) };
    return { hit: true, out: { deal_id: d.id } };
  }
  if (sub === "start") return step("in_progress");
  if (sub === "dispute") { d.state = "disputed"; d.dispute_id = "dsp_1"; return { hit: true, out: { dispute_id: "dsp_1" } }; }
  const mm = /^milestones\/([^/]+)\/(deliver|approve)$/.exec(sub);
  if (mm) {
    const ms = d.milestones.find((x) => x.id === mm[1]);
    if (!ms) return { hit: true, status: 404, error: "milestone not found" };
    ms.state = mm[2] === "deliver" ? "delivered" : "released";
    if (d.milestones.every((x) => x.state === "released")) d.state = "released";
    return { hit: true, out: view(d, me) };
  }
  return { hit: false };
}
