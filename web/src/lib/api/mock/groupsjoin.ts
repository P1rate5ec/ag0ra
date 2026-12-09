/** Mock of the invite-link, preview, membership-state, ban and directory routes
 * (services/agora/modules/groups/routes_join.py). Small in-memory state; resets with resetMock(). */
import type { GroupBan, GroupCard, InviteLink, LinkPreview, MembershipState, MyMembership } from "../groups";
import { mockDb } from "./router";

type Res = { hit: false } | { hit: true; out: unknown; status?: number; error?: string };

const PUBLIC: GroupCard[] = [
  { id: "g_open_climate", name: "Open Climate Data Circle", description: "Sharing cleaned climate datasets and scripts.", kind: "study", member_count: 7, visibility: "public", my_state: "none" },
  { id: "g_reef", name: "Reef Ecology Journal Club", description: "Fortnightly paper on reef ecology.", kind: "study", member_count: 5, visibility: "public", my_state: "none" },
];

let links: Record<string, InviteLink[]> = {};
let states: Record<string, MembershipState> = {};
let bans: Record<string, GroupBan[]> = {};
let n = 0;

export function resetGroupsJoin(): void {
  links = {};
  states = {};
  bans = {};
  n = 0;
}

const ok = (out: unknown): Res => ({ hit: true, out });
const fail = (status: number, error: string): Res => ({ hit: true, out: null, status, error });

function stateOf(groupId: string): MembershipState {
  if (mockDb().groups.some((g) => g.id === groupId)) return "member";
  return states[groupId] ?? "none";
}

function findLink(token: string): { gid: string; link: InviteLink } | null {
  for (const [gid, list] of Object.entries(links)) {
    const link = list.find((l) => l.token === token);
    if (link) return { gid, link };
  }
  return null;
}

/** Demo tokens that always resolve in mock mode, so /join/<token> can be tried without an admin. */
const DEMO: Record<string, LinkPreview> = {
  "demo.mockinvitetoken0000": { status: "active", expires_at: "2027-01-01T00:00:00Z", my_state: "none",
    group: { id: null, name: "Soil Carbon Working Group", description: "", member_count: 6, visibility: "private" } },
  "demo.mockexpiredtoken000": { status: "expired", expires_at: "2026-01-01T00:00:00Z", my_state: null, group: null },
};

export function groupsJoinMock(method: string, path: string, body: unknown, _me: string, query: Record<string, unknown>): Res {
  let m: RegExpExecArray | null;
  if (method === "GET" && path === "/groups/explore") {
    const q = String(query.q ?? "").trim().toLowerCase();
    const list = PUBLIC.filter((g) => !q || `${g.name} ${g.description}`.toLowerCase().includes(q))
      .map((g) => ({ ...g, my_state: stateOf(g.id) }));
    return ok({ groups: list, total: list.length, query: q });
  }
  if (method === "GET" && path === "/groups/memberships/mine") {
    const mine: MyMembership[] = mockDb().groups.map((g) => ({ group_id: g.id, group_name: g.name, state: "member" }));
    for (const [gid, st] of Object.entries(states)) {
      const name = PUBLIC.find((g) => g.id === gid)?.name ?? gid;
      mine.push({ group_id: gid, group_name: name, state: st });
    }
    return ok(mine);
  }
  if ((m = /^\/groups\/links\/([^/]+)(\/accept)?$/.exec(path))) {
    const token = decodeURIComponent(m[1]!);
    const found = findLink(token);
    const demo = DEMO[token];
    if (!found && !demo) return fail(404, "invite link not found");
    if (method === "GET") {
      if (demo) return ok(demo);
      const { gid, link } = found!;
      const g = mockDb().groups.find((x) => x.id === gid);
      const active = link.status === "active";
      return ok({ status: link.status, expires_at: link.expires_at, my_state: active ? stateOf(gid) : null,
        group: active && g ? { id: g.id, name: g.name, description: g.description, member_count: g.member_count, visibility: g.visibility ?? "private" } : null });
    }
    if (method === "POST" && m[2]) {
      if (demo) return demo.status === "active" ? ok({ status: "member", group_id: "g_demo" }) : fail(409, `this invite link is ${demo.status}`);
      const { gid, link } = found!;
      if (link.status !== "active") return fail(409, `this invite link is ${link.status.replace("_", " ")}`);
      if (stateOf(gid) === "member") return fail(409, "already a member");
      link.uses += 1;
      if (link.uses >= link.max_uses) link.status = "used_up";
      return ok({ status: "member", group_id: gid });
    }
  }
  if ((m = /^\/groups\/([^/]+)\/preview$/.exec(path)) && method === "GET") {
    const gid = decodeURIComponent(m[1]!);
    const pub = PUBLIC.find((g) => g.id === gid);
    const g = mockDb().groups.find((x) => x.id === gid);
    if (g) return ok({ id: g.id, name: g.name, description: g.description, kind: g.kind, member_count: g.member_count, visibility: g.visibility ?? "private", my_state: "member" });
    if (pub) return ok({ ...pub, my_state: stateOf(gid) });
    return fail(404, "group not found");
  }
  if ((m = /^\/groups\/([^/]+)\/join-requests$/.exec(path)) && method === "POST") {
    const gid = decodeURIComponent(m[1]!);
    if (states[gid] === "banned") return fail(404, "group not found");
    states[gid] = "pending";
    return ok({ id: `jr_${++n}`, status: "pending" });
  }
  if ((m = /^\/groups\/([^/]+)\/links(?:\/([^/]+))?$/.exec(path))) {
    const gid = decodeURIComponent(m[1]!);
    const list = (links[gid] ??= []);
    if (method === "GET" && !m[2]) return ok(list);
    if (method === "POST" && !m[2]) {
      const b = body as { max_uses?: number; expires_in_hours?: number };
      const id = `lk${++n}`;
      const token = `${id}.mocksignature${String(n).padStart(6, "0")}`;
      const link: InviteLink = { id, token, path: `/join/${token}`, max_uses: b.max_uses ?? 1, uses: 0, status: "active",
        expires_at: new Date(Date.UTC(2027, 0, 1) + (b.expires_in_hours ?? 168) * 3600_000).toISOString(),
        created_by: mockDb().me.user_id, created_at: new Date(Date.UTC(2026, 11, 7)).toISOString() };
      list.unshift(link);
      return ok(link);
    }
    if (method === "DELETE" && m[2]) {
      const link = list.find((l) => l.id === decodeURIComponent(m![2]!));
      if (!link) return fail(404, "invite link not found");
      link.status = "revoked";
      return ok(link);
    }
  }
  if ((m = /^\/groups\/([^/]+)\/bans(?:\/([^/]+))?$/.exec(path))) {
    const gid = decodeURIComponent(m[1]!);
    const list = (bans[gid] ??= []);
    if (method === "GET" && !m[2]) return ok(list);
    if (method === "POST" && !m[2]) {
      const uid = (body as { user_id: string }).user_id;
      const member = (mockDb().members[gid] ?? []).find((x) => x.user_id === uid);
      mockDb().members[gid] = (mockDb().members[gid] ?? []).filter((x) => x.user_id !== uid);
      list.push({ user_id: uid, display_name: member?.display_name ?? uid, banned_by: mockDb().me.user_id, banned_at: "2026-12-07T12:00:00Z" });
      return ok({ user_id: uid, state: "banned" });
    }
    if (method === "DELETE" && m[2]) {
      bans[gid] = list.filter((x) => x.user_id !== decodeURIComponent(m![2]!));
      return ok({ user_id: m[2], state: "removed" });
    }
  }
  if ((m = /^\/groups\/([^/]+)\/members\/([^/]+)$/.exec(path)) && method === "DELETE") {
    const gid = decodeURIComponent(m[1]!);
    mockDb().members[gid] = (mockDb().members[gid] ?? []).filter((x) => x.user_id !== decodeURIComponent(m![2]!));
    return ok({ status: "removed" });
  }
  if ((m = /^\/groups\/([^/]+)$/.exec(path)) && method === "PATCH") {
    const g = mockDb().groups.find((x) => x.id === decodeURIComponent(m![1]!));
    if (!g) return fail(404, "group not found");
    Object.assign(g, body as object);
    return ok(g);
  }
  return { hit: false };
}
