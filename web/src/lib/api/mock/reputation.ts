/** Mock of services/agora/modules/reputation/router.py. Thresholds copy data/rules.json (a proposal). */
type Obj = Record<string, unknown>;
type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, out: null, status, error });

export const TIERS = ["Scholar", "Encyclopedist", "Psychohistorian", "First Speaker", "Bombadil"];
export const LEVELS = ["Rama", "Delta-V", "Baxter", "Axiom", "Parallax"];
export const THRESHOLDS = [0, 15, 75, 190, 365, 610, 925, 1320, 1790, 2350, 2995, 3725, 4550, 5470, 6490,
  7605, 8820, 10140, 11565, 13100, 14740, 16490, 18350, 20325, 22415];
const AWARDS: Record<string, [string, number]> = {
  prime_radiant: ["The Prime Radiant", 100], vault: ["The Vault", 25], seldon_crisis: ["Seldon Crisis", 50],
  whisper_ship: ["The Whisper-Ship", 25], peer: ["Peer award", 5],
};
const nameOf = (step: number) => [TIERS[Math.floor((step - 1) / 5)]!, LEVELS[(step - 1) % 5]!] as const;

export function rankFor(total: number): Obj {
  let step = 1;
  THRESHOLDS.forEach((t, i) => { if (total >= t) step = i + 1; });
  const [tier, level] = nameOf(step);
  const next = step < 25 ? THRESHOLDS[step]! : null;
  const base = THRESHOLDS[step - 1]!;
  return {
    tier, level, name: `${tier} · ${level}`, step, steps: 25, radiants: total, parsecs: Math.floor(total / 1000),
    next_at: next, next_name: next === null ? null : nameOf(step + 1).join(" · "),
    progress: next === null ? 1 : Math.min(1, Math.round(((total - base) / (next - base)) * 1000) / 1000),
  };
}

const ago = (d: number) => new Date(Date.now() - d * 86_400_000).toISOString();
interface State { visibility: string; credits: Obj[]; awards: Obj[]; given: number; others: Record<string, { visibility: string; radiants: number }> }
const fresh = (): State => ({
  visibility: "private",
  credits: [
    { id: "rc3", amount: 10, requested: 10, source_event: "assists.accepted", source_id: "as_2", reversal: false, reason: "", created_at: ago(1) },
    { id: "rc2", amount: 5, requested: 5, source_event: "interview.rated", source_id: "u_lin:u_ada", reversal: false, reason: "", created_at: ago(9) },
    { id: "rc1", amount: 10, requested: 10, source_event: "missingpiece.resolved", source_id: "mp_1", reversal: false, reason: "", created_at: ago(40) },
    { id: "rc0", amount: 175, requested: 175, source_event: "award.seldon_crisis", source_id: "aw_0", reversal: false, reason: "", created_at: ago(60) },
  ],
  awards: [{ id: "aw_0", kind: "seldon_crisis", name: "Seldon Crisis", group_id: null, target_kind: null, target_id: null,
    visible: true, revoked: false, created_at: ago(60), giver_id: "u_staff", receiver_id: "u_ada", note: "Rescued the cohort analysis." }],
  given: 0,
  others: { u_lin: { visibility: "public", radiants: 640 }, u_sofia: { visibility: "private", radiants: 90 } },
});
let st = fresh();
export function resetReputation(): void {
  st = fresh();
}
const publicAward = (a: Obj): Obj => ({ id: a.id, kind: a.kind, name: a.name, group_id: a.group_id, target_kind: a.target_kind,
  target_id: a.target_id, visible: a.visible, revoked: a.revoked, created_at: a.created_at });
const total = () => st.credits.reduce((s, c) => s + Number(c.amount), 0);
const settings = () => ({ rank_visibility: st.visibility, under_review: false, visibility_levels: ["public", "connections", "private"] });

export function reputationMock(method: string, path: string, body: unknown, me: string): Res {
  if (!path.startsWith("/reputation/")) return { hit: false };
  const b = (body ?? {}) as Obj;
  if (method === "GET" && path === "/reputation/ladder") {
    return ok({
      points: "Radiants", radiants_per_parsec: 1000, mascot: "Finn", tiers: TIERS, levels: LEVELS,
      steps: THRESHOLDS.map((r, i) => ({ step: i + 1, tier: nameOf(i + 1)[0], level: nameOf(i + 1)[1], radiants: r })),
      awards: Object.entries(AWARDS).map(([kind, [name, radiants]]) => ({ kind, name, radiants })),
      earn: [], caps: {}, unlocks: {}, proposal: true, note: "Names are final. Numbers are proposals.",
    });
  }
  if (method === "GET" && path === "/reputation/me") {
    return ok({ user_id: me, rank: rankFor(total()), recent: st.credits, awards: st.awards, chronons: 3,
      vectors: [{ field: "Ecology", share: 0.6 }, { field: "Statistics", share: 0.4 }], unlocks: [],
      peer_awards_left: 3 - st.given, settings: settings(), proposal: true });
  }
  if (path === "/reputation/settings") {
    if (method === "GET") return ok(settings());
    if (method === "PUT") {
      const v = String(b.rank_visibility ?? "");
      if (!["public", "connections", "private"].includes(v)) return err(422, "rank_visibility must be public, connections or private");
      st.visibility = v;
      return ok(settings());
    }
  }
  const u = /^\/reputation\/user\/([^/]+)$/.exec(path);
  if (u && method === "GET") {
    const id = u[1]!;
    const o = id === me ? { visibility: "public", radiants: total() } : st.others[id];
    if (!o) return err(404, "member not found");
    if (o.visibility !== "public") return ok({ user_id: id, visible: false });
    const r = rankFor(o.radiants);
    return ok({ user_id: id, visible: true, under_review: false,
      rank: { tier: r.tier, level: r.level, name: r.name, step: r.step, steps: 25, parsecs: r.parsecs },
      awards: id === me ? st.awards.filter((a) => a.visible).map(publicAward) : [] });
  }
  if (method === "POST" && path === "/reputation/awards") {
    if (b.kind !== "peer") return err(403, "only moderator or group admin can give this award");
    if (b.receiver_id === me) return err(400, "you cannot give yourself an award");
    if (st.given >= 3) return err(429, "you have given all your peer awards for this week");
    st.given += 1;
    return ok({ id: `aw_${st.given + 10}`, kind: "peer", name: "Peer award", group_id: null, target_kind: null, target_id: null,
      visible: true, revoked: false, created_at: new Date().toISOString(), giver_id: me, receiver_id: b.receiver_id, note: "" });
  }
  const v = /^\/reputation\/awards\/([^/]+)\/visibility$/.exec(path);
  if (v && method === "POST") {
    const a = st.awards.find((x) => x.id === v[1]);
    if (!a) return err(404, "award not found");
    a.visible = Boolean(b.visible);
    return ok(a);
  }
  return { hit: false };
}
