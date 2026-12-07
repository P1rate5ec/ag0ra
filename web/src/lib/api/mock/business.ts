/** In-memory mock of /business routes (shapes match services/agora/modules/business). */
type Obj = Record<string, unknown>;
type Res = { hit: boolean; out?: unknown; status?: number; error?: string };
const ok = (out: unknown): Res => ({ hit: true, out });
const err = (status: number, error: string): Res => ({ hit: true, status, error });

const PLANS = [
  { id: "startup_free", label: "Startup listing", price_minor: 0, currency: "CAD", kinds: ["startup"], seats: 2, open_briefs: 1, contacts_per_month: 0, verified_badge: false,
    summary: "A startup page in the directory and one open brief. Members come to you." },
  { id: "startup_plus", label: "Startup", price_minor: 4900, currency: "CAD", kinds: ["startup"], seats: 5, open_briefs: 5, contacts_per_month: 15, verified_badge: false,
    summary: "Five briefs, five seats, and 15 intro requests a month to members who opted in." },
  { id: "business", label: "Business", price_minor: 34900, currency: "CAD", kinds: ["startup", "business"], seats: 10, open_briefs: 20, contacts_per_month: 75, verified_badge: true,
    summary: "Verified page, 20 briefs, 10 seats, 75 intro requests a month, aggregate brief stats." },
  { id: "partner", label: "Partner", price_minor: null, currency: "CAD", kinds: ["startup", "business"], seats: 50, open_briefs: 100, contacts_per_month: 300, verified_badge: true,
    summary: "From CAD 2,000/month: sponsored research rooms, private challenges, SSO, invoicing." },
];
const CATS = ["hiring", "consulting", "advisory", "beta_testing", "research_partnership", "pilot"];
const NEVER = ["Searching or browsing members", "Member lists, exports or contact details", "Ads targeted with member data",
  "AI profiling of members", "Messages to members who did not opt in"];

function seed() {
  const now = new Date().toISOString();
  return {
    orgs: [
      { id: "org_1", slug: "mycelia-labs", name: "Mycelia Labs", kind: "startup", tagline: "Fungal networks as living sensors.", about: "Three ecologists turning soil fungi into cheap field sensors.",
        website: "", location: "Toronto", fields: ["Ecology", "Cell biology"], stage: "seed", team_size: 4, founded_year: 2025, looking_for: ["beta_testing", "advisory"],
        plan: "startup_plus", verified: false, plan_label: "Startup" },
      { id: "org_2", slug: "northwind-bio", name: "Northwind Bio", kind: "business", tagline: "Protein design for crop resilience.", about: "Mid-size agri-biotech.",
        website: "", location: "Guelph", fields: ["Cell biology", "Mathematics"], stage: "established", team_size: 120, founded_year: 2012, looking_for: ["research_partnership", "hiring"],
        plan: "business", verified: true, plan_label: "Business" },
    ] as Obj[],
    briefs: [
      { id: "br_1", org_id: "org_1", category: "beta_testing", title: "Try our soil sensor kit for 3 weeks", body: "We ship a kit; you log readings next to your usual probes.",
        fields: ["Ecology"], compensation: "Kit is yours to keep", remote: true, status: "open", created_at: now },
      { id: "br_2", org_id: "org_2", category: "research_partnership", title: "Co-author a drought-stress protein study", body: "Looking for a lab with field trial data.",
        fields: ["Cell biology"], compensation: "Funded, CAD 40k", remote: true, status: "open", created_at: now },
    ] as Obj[],
    seats: [{ id: "seat_1", org_id: "org_1", user_id: "__me__", role: "owner", accepted: true }] as Obj[],
    hands: [{ id: "h_1", brief_id: "br_1", org_id: "org_1", note: "I run a moss lab and can test in bogs.", status: "pending", conversation_id: null,
      member: { pen_name: "quiet-heron", badges: ["ORCID-verified"] }, mine: false }] as Obj[],
    intros: [{ id: "in_1", org: "Northwind Bio", category: "research_partnership", message: "Your drought papers fit our study. Open to a chat?", status: "pending", conversation_id: null }] as Obj[],
    optin: { categories: ["research_partnership"], paused: false },
    plans_requested: [] as Obj[],
  };
}
let st = seed();
export function resetBusiness(): void { st = seed(); }

const orgOf = (id: string) => st.orgs.find((o) => o.id === id || o.slug === id);
const planOf = (o: Obj) => PLANS.find((p) => p.id === o.plan)!;
const role = (o: Obj, me: string) => (st.seats.find((s) => s.org_id === o.id && (s.user_id === me || s.user_id === "__me__") && s.accepted)?.role as string) ?? null;
const openBriefs = (oid: unknown) => st.briefs.filter((b) => b.org_id === oid && b.status === "open");
const orgView = (o: Obj, me: string) => ({ ...o, verified: Boolean(o.verified) && planOf(o).verified_badge, open_briefs: openBriefs(o.id), my_role: role(o, me) });

export function businessMock(method: string, path: string, body: unknown, me: string, query: Record<string, unknown> = {}): Res {
  if (!path.startsWith("/business")) return { hit: false };
  const p = path.slice("/business".length);
  const b = (body ?? {}) as Obj;
  let m: RegExpMatchArray | null;
  if (method === "GET" && p === "/plans") return ok({ plans: PLANS, categories: CATS, stages: ["idea", "pre_seed", "seed", "series_a", "growth", "established"], never_for_sale: NEVER, annual_months_charged: 10, members_pay: 0 });
  if (method === "GET" && p === "/directory") {
    const field = String(query.field ?? "").toLowerCase();
    return ok(st.orgs.filter((o) => (!query.kind || o.kind === query.kind) && (!field || (o.fields as string[]).some((f) => f.toLowerCase() === field))
      && (!query.looking_for || (o.looking_for as string[]).includes(String(query.looking_for)))
      && (!query.q || `${o.name} ${o.tagline}`.toLowerCase().includes(String(query.q).toLowerCase())))
      .map((o) => ({ slug: o.slug, name: o.name, kind: o.kind, tagline: o.tagline, fields: o.fields, stage: o.stage, looking_for: o.looking_for, location: o.location,
        verified: Boolean(o.verified) && planOf(o).verified_badge, open_briefs: openBriefs(o.id).length })));
  }
  if (method === "GET" && (m = p.match(/^\/orgs\/([^/]+)$/))) { const o = orgOf(m[1]!); return o ? ok(orgView(o, me)) : err(404, "organisation not found"); }
  if (method === "GET" && p === "/briefs") {
    return ok(st.briefs.filter((x) => x.status === "open" && (!query.category || x.category === query.category)).map((x) => {
      const o = orgOf(String(x.org_id))!;
      return { ...x, org: { slug: o.slug, name: o.name, kind: o.kind, verified: Boolean(o.verified) }, matches_my_fields: true };
    }));
  }
  if (method === "GET" && p === "/me") {
    return ok({ orgs: st.seats.map((s) => { const o = orgOf(String(s.org_id))!; return { seat_id: s.id, role: s.role, accepted: s.accepted, slug: o.slug, name: o.name, kind: o.kind, plan: o.plan, status: "active" }; }),
      hands: st.hands.filter((h) => h.mine).map((h) => ({ id: h.id, brief_id: h.brief_id, org: orgOf(String(h.org_id))?.name, status: h.status })), intros: st.intros, optin: st.optin });
  }
  if (method === "PUT" && p === "/me/optin") { st.optin = { categories: (b.categories as string[]) ?? [], paused: Boolean(b.paused) }; return ok(st.optin); }
  if (method === "POST" && p === "/me/stop-all") { st.optin = { categories: [], paused: true }; return ok(st.optin); }
  if (method === "POST" && (m = p.match(/^\/briefs\/([^/]+)\/hands$/))) {
    const br = st.briefs.find((x) => x.id === m![1]);
    if (!br) return err(404, "brief not found or closed");
    if (st.hands.some((h) => h.brief_id === br.id && h.mine)) return err(409, "you already raised your hand on this brief");
    const h = { id: `h_${st.hands.length + 1}`, brief_id: br.id, org_id: br.org_id, note: b.note ?? "", status: "pending", conversation_id: null, member: { pen_name: "you", badges: [] }, mine: true };
    st.hands.push(h);
    return ok({ id: h.id });
  }
  if (method === "POST" && (m = p.match(/^\/(intros|hands)\/([^/]+)\/answer$/))) {
    const list = m[1] === "intros" ? st.intros : st.hands;
    const row = list.find((x) => x.id === m![2]);
    if (!row) return err(404, "not found");
    row.status = b.accept ? "accepted" : "declined";
    row.conversation_id = b.accept ? "dm_mock" : null;
    return ok({ id: row.id, status: row.status, conversation_id: row.conversation_id });
  }
  if (method === "POST" && p === "/orgs") {
    const name = String(b.name ?? "").trim();
    if (name.length < 2) return err(422, "name is required");
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    const kind = (b.kind as string) ?? "startup";
    const o = { id: `org_${st.orgs.length + 1}`, slug, name, kind, tagline: b.tagline ?? "", about: b.about ?? "", website: "", location: b.location ?? "", fields: b.fields ?? [],
      stage: b.stage ?? "idea", team_size: b.team_size ?? 1, founded_year: null, looking_for: b.looking_for ?? [], plan: kind === "startup" ? "startup_free" : "business", verified: false,
      plan_label: kind === "startup" ? "Startup listing" : "Business" };
    st.orgs.push(o);
    st.seats.push({ id: `seat_${st.seats.length + 1}`, org_id: o.id, user_id: me, role: "owner", accepted: true });
    return ok(orgView(o, me));
  }
  if ((m = p.match(/^\/orgs\/([^/]+)\/(briefs|hands|usage|plan-requests)$/))) {
    const o = orgOf(m[1]!);
    if (!o) return err(404, "organisation not found");
    if (!role(o, me)) return err(403, "you do not hold a seat with that role in this organisation");
    const plan = planOf(o);
    if (m[2] === "briefs" && method === "POST") {
      if (openBriefs(o.id).length >= plan.open_briefs) return err(409, "open brief limit for this plan reached; close one or change plan");
      const x = { id: `br_${st.briefs.length + 1}`, org_id: o.id, ...b, fields: b.fields ?? [], status: "open", created_at: new Date().toISOString() };
      st.briefs.push(x);
      return ok(x);
    }
    if (m[2] === "hands") return ok(st.hands.filter((h) => h.org_id === o.id && !h.mine));
    if (m[2] === "usage") return ok({ plan: o.plan, label: plan.label, intros_used: 3, intros_quota: plan.contacts_per_month, open_briefs: openBriefs(o.id).length, open_briefs_quota: plan.open_briefs, seats_quota: plan.seats });
    if (m[2] === "plan-requests") { st.plans_requested.push({ org: o.id, ...b }); return ok({ id: "pr_1", status: "pending", note: "Staff confirm plan changes after billing is set up." }); }
  }
  if (method === "POST" && (m = p.match(/^\/briefs\/([^/]+)\/close$/))) {
    const br = st.briefs.find((x) => x.id === m![1]);
    if (!br) return err(404, "brief not found");
    br.status = "closed";
    return ok(br);
  }
  return err(404, `mock: no route ${method} /business${p}`);
}
