/**
 * Group invite links (audit Kimi M10). Signed links (plan Phase 2 item 5): an admin creates `<origin>/join/<token>`
 * with `token = <link id>.<signature>`; opening it shows a preview and joins at once (no admin approval: the admin
 * made the link). Older `/join/<group id>` links keep working as "ask to join" links. A member shares `<origin>/join/<group id>` instead of a raw id; the join form
 * also accepts a pasted group page link (`/chats/<id>`), a `?group=<id>` link, a bare id (the old path) or a group
 * name, which is looked up with the groups search (only groups the search shows the member: discoverable, open ones).
 * Joining by link still sends a join request that a group admin approves; the link grants nothing by itself.
 */
export type GroupRef =
  | { kind: "token"; token: string }
  | { kind: "id"; id: string }
  | { kind: "name"; q: string }
  | { kind: "empty" };

/** A signed invite token: a link id, a dot, then a base64url signature. */
const TOKEN_RE = /^[A-Za-z0-9_-]{2,64}\.[A-Za-z0-9_-]{16,64}$/;

export function looksLikeInviteToken(s: string): boolean {
  return TOKEN_RE.test(s);
}

/** Server ids are 32 hex characters (core/ids.py); prefixed ids (`g_...`, `grp_...`) are accepted too. */
const ID_RE = /^(?:[0-9a-f]{32}|[a-z]{1,8}_[A-Za-z0-9_-]{2,64})$/i;
const PATH_RE = /\/(?:join|chats)\/([^/?#\s]+)/;

export function looksLikeGroupId(s: string): boolean {
  return ID_RE.test(s);
}

export function parseGroupRef(input: string): GroupRef {
  const s = input.trim();
  if (!s) return { kind: "empty" };
  if (/^(https?:\/\/|\/)/i.test(s) || /^[\w.-]+\.[a-z]{2,}\//i.test(s)) {
    let url: URL | null = null;
    try {
      url = new URL(/^https?:\/\//i.test(s) ? s : s.startsWith("/") ? `https://x${s}` : `https://${s}`);
    } catch {
      url = null;
    }
    if (url) {
      const m = PATH_RE.exec(url.pathname);
      const id = m ? decodeURIComponent(m[1]!) : url.searchParams.get("group");
      if (id && looksLikeInviteToken(id)) return { kind: "token", token: id };
      if (id) return { kind: "id", id };
    }
  }
  if (looksLikeInviteToken(s)) return { kind: "token", token: s };
  if (looksLikeGroupId(s)) return { kind: "id", id: s };
  return { kind: "name", q: s };
}

/** The link a member shares: `<origin>/join/<id>`. */
export function groupJoinLink(groupId: string, origin = typeof window !== "undefined" ? window.location.origin : ""): string {
  return `${origin}/join/${encodeURIComponent(groupId)}`;
}

/** The full URL of a signed invite link (`InviteLink.path` is `/join/<token>`). */
export function inviteLinkUrl(path: string, origin = typeof window !== "undefined" ? window.location.origin : ""): string {
  return `${origin}${path}`;
}

/** The link's group reference, decoded; a malformed escape (`%E0%A4%A`) is kept as typed instead of crashing the
 * page (review R8): the server then answers "not found" like for any unknown link. */
export function decodeRef(raw: string | undefined): string {
  if (!raw) return "";
  try {
    return decodeURIComponent(raw);
  } catch {
    return raw;
  }
}
