/**
 * Generic mock for registry-driven features (src/lib/features.ts): list paths return seeded fixtures, creates
 * append to the matching list, item actions record a status. Used when no explicit route in router.ts matches.
 */
import { FEATURES } from "@/lib/features";

type Obj = Record<string, unknown>;
const now = () => new Date().toISOString();

function seeds(): Record<string, unknown> {
  const t = "2026-12-04T10:00:00Z";
  return {
    "/missingpiece/inbox": [{ id: "mp_1", title: "Need help fitting a mixed-effects model with crossed random effects", skills: ["R", "lme4"], status: "open", my_status: "pinged", created_at: t }],
    "/missingpiece/board": [{ id: "mp_2", title: "Looking for someone with cryo-EM grid prep experience", skills: ["cryo-EM"], field: "Structural biology", created_at: t }],
    "/missingpiece/opportunities": [{ id: "op_1", kind: "grant", title: "Open Science Seed Fund 2027", deadline: "2027-02-01", fields: ["Ecology"], created_at: t }],
    "/missingpiece/replications": [{ id: "rc_1", title: "Replicate: soil fungi nitrogen transfer", subject_kind: "paper", status: "open", required_agreeing: 2, created_at: t }],
    "/seal/mine": [{ id: "seal_1", kind: "vault", status: "anchored", sha256: "2a36e5f5…d3da", created_at: t }],
    "/ipregistry/public": [{ id: "ip_1", kind: "dataset", title: "Alpine soil cores 2025", license: "CC-BY-4.0", created_at: t }],
    "/agents/approvals": [{ id: "ap_1", kind: "post", summary: "Draft post: weekly reading list", status: "pending", created_at: t }],
    "/agents/personal": { name: "Ada's agent", label: "AI", status: "active" },
    "/agents/usage": { tokens_today: 1200, daily_tokens: 50000 },
    "/bots/directory": [{ id: "bot_arxiv", name: "arXiv digest", handle: "arxiv-digest", kind: "builtin", commands: ["/arxiv"], status: "active" }],
    "/payments/me/wallet": { balance_minor: 0, currency: "USD", mode: "sandbox" },
    "/workspaces/catalog": { provider: "fake", automatic: true, regions: [{ id: "ams", city: "Amsterdam", country: "NL" }, { id: "fra", city: "Frankfurt", country: "DE" }],
      plans: [{ id: "small-1c-2g", vcpus: 1 }, { id: "medium-2c-4g", vcpus: 2 }], templates: [{ id: "notebooks", label: "Notebooks (JupyterHub)" }, { id: "files", label: "Files (Nextcloud)" }],
      upload_rules: ["malware_scan", "strip_metadata", "redact_personal_data"] },
    "/workspaces/catalog?installs=true": { installs: {
      fields: ["ai", "biology", "data", "general", "math", "writing"], base_fields: ["general", "ai", "data", "writing"], tiers: ["open", "source-available", "free", "paid", "restricted"],
      recommended: ["essentials"], note: "Nothing installs unless you pick it.",
      bundles: [
        { id: "essentials", label: "Essentials", summary: "Everyday command-line tools.", field: "general", fields: ["general"], tools: ["ripgrep", "uv"], optional: ["btop"] },
        { id: "biology", label: "Biology", summary: "Sequence analysis.", field: "biology", fields: ["biology"], tools: ["samtools"], optional: ["salmon"] },
        { id: "bioimage", label: "Bioimage analysis", field: "biology", fields: ["biology"], tools: [], optional: ["fiji", "napari"], caveat: "Fiji checks for updates unless switched off." },
        { id: "math-formal", label: "Formal maths", field: "math", fields: ["math"], tools: ["lean4"], optional: [] },
      ],
      tools: { ripgrep: { name: "ripgrep", tier: "open" }, uv: { name: "uv", tier: "open" }, btop: { name: "btop", tier: "open" }, samtools: { name: "samtools", tier: "open" },
        salmon: { name: "Salmon", tier: "open" }, fiji: { name: "Fiji", tier: "open" }, napari: { name: "napari", tier: "open" }, lean4: { name: "Lean 4", tier: "open" } } } },
    "/rosetta/report": { label: "AI", items: [{ key: "k1", problem: "Tracking cells across frames", explanation: "Optimal transport methods from economics match distributions between snapshots.", paper: { title: "Optimal transport for single-cell trajectories", field: "Economics" } }] },
    "/assists/received": [{ id: "as_1", text: "Spotted the bug in my bootstrap code", giver_id: "u_grace", status: "pending", created_at: t }],
    "/tally/questions": [],
    "/overmyshoulder/pings": [{ id: "oms_1", instrument: "Confocal microscope", problem: "Laser line drops out at 488 nm", urgency: "high", ping_status: "accepted" }],
    "/coldread/invitations": [{ assignment_id: "cra_1", status: "invited", window_seconds: 60 }],
    "/frontdesk/desks/mine": [{ id: "desk_1", slug: "soil-fungi-2026", title: "Soil fungi route nitrogen to seedlings", status: "active", away: false }],
  };
}

let store: Record<string, unknown> = seeds();
export function resetGeneric(): void {
  store = seeds();
}

function patternOf(p: string): RegExp {
  return new RegExp(`^${p.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace(/\\?\{\w+\\?\}/g, "[^/]+")}$`);
}

export function genericMock(method: string, path: string, body: unknown, me: string): { hit: boolean; out?: unknown } {
  const sections = FEATURES.flatMap((f) => f.sections);
  const cr = /^\/coldread\/reads\/([^/]+)\/(open|answer)$/.exec(path);
  if (method === "POST" && cr) {
    store["/coldread/invitations"] = ((store["/coldread/invitations"] as Obj[]) ?? []).map((a) => (a.assignment_id === cr[1] ? { ...a, status: cr[2] === "open" ? "opened" : "answered" } : a));
    return { hit: true, out: cr[2] === "open"
      ? { assignment_id: cr[1], title: "Mycorrhizal routing of nitrogen", text: "We show that fungal networks preferentially route nitrogen to shaded seedlings under drought.", window_seconds: 60, questions: { about: "What is this about?", found: "What did they find?", matters: "Why does it matter?", confused: "What confused you?" }, notice: "Confidential. Shown once." }
      : { status: "answered" } };
  }
  if (method === "GET") {
    if (path in store) return { hit: true, out: store[path] };
    const s = sections.find((x) => x.list && patternOf(x.list).test(path));
    if (s) return { hit: true, out: s.single ? {} : [] };
    const link = sections.flatMap((x) => x.actions ?? []).find((a) => a.method === "GET" && a.openUrl && patternOf(a.path).test(path));
    if (link) return { hit: true, out: { [link.openUrl!]: "https://meet.jit.si/agora-mock-session" } };
    return { hit: false };
  }
  const create = sections.find((x) => x.create && method === (x.create.method ?? "POST") && patternOf(x.create.path).test(path));
  if (create) {
    const item: Obj = { id: `mock_${Math.random().toString(36).slice(2, 8)}`, ...(body as Obj), status: "open", owner_id: me, created_at: now() };
    if (create.list && !create.single) {
      const key = listFor(create.create!.path, create.list, path, body as Obj);
      const list = Array.isArray(store[key]) ? (store[key] as Obj[]) : [];
      store[key] = [item, ...list];
    }
    return { hit: true, out: item };
  }
  const action = sections.flatMap((x) => x.actions ?? []).find((a) => (a.method ?? "POST") === method && patternOf(a.path).test(path));
  if (action) {
    const id = path.split("/").find((seg) => Object.values(store).some((v) => Array.isArray(v) && (v as Obj[]).some((i) => i.id === seg)));
    for (const [k, v] of Object.entries(store)) {
      if (!Array.isArray(v)) continue;
      if (method === "DELETE") store[k] = (v as Obj[]).filter((i) => i.id !== id);
      else store[k] = (v as Obj[]).map((i) => (i.id === id ? { ...i, status: action.label.toLowerCase() } : i));
    }
    return { hit: true, out: { ok: true } };
  }
  return { hit: false };
}

/** Resolve a list template against the concrete create path (shares `{group_id}` etc. by position). */
function listFor(createTpl: string, listTpl: string, concrete: string, body: Obj | undefined): string {
  const vars: Record<string, string> = {};
  const vals = concrete.split("/");
  createTpl.split("/").forEach((seg, i) => {
    const m = /^\{(\w+)\}$/.exec(seg);
    if (m && vals[i]) vars[m[1]!] = vals[i]!;
  });
  return listTpl.replace(/\{(\w+)\}/g, (_m, k: string) => vars[k] ?? String(body?.[k] ?? k));
}
