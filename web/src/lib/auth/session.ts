/**
 * Session store. Nothing here is logged.
 *
 * Storage: the session (access token, and for Keycloak sign-ins the refresh token and id token) lives in
 * sessionStorage (cleared when the tab closes, never shared with other tabs or written to disk like localStorage),
 * read through an in-memory cache so React can subscribe to it (`subscribeSession` / `getSessionState`).
 *
 * Trade-off (audit H7): keeping the refresh token in sessionStorage, next to the access token the app already kept
 * there, lets a reload keep the member signed in. Script injected into the page (XSS) could read it; the same script
 * could already read the access token and act as the member while the page is open. The guard against that is the
 * per-request nonce CSP (src/proxy.ts), the same guard the IndexedDB keystore relies on. The realm limits the damage:
 * refresh tokens rotate and are single-use (`revokeRefreshToken`, `refreshTokenMaxReuse: 0`), so a stolen one dies
 * the first time either side uses it, and the SSO session idles out after 30 minutes. A backend-for-frontend with an
 * httpOnly cookie would remove the token from script entirely; that is a larger change for later.
 */
export interface Session {
  accessToken: string;
  /** "dev" = Bearer dev:<user_id>; "oidc" = Keycloak access token. */
  kind: "dev" | "oidc";
  userId: string;
  /** Access token expiry (ms since epoch). */
  expiresAt?: number;
  idToken?: string;
  /** Keycloak refresh token (oidc only). */
  refreshToken?: string;
  /** Refresh token expiry (ms since epoch); unknown when Keycloak did not say. */
  refreshExpiresAt?: number;
}

export interface SessionState {
  /** While `expired`, the ended session without its tokens, so screens stay mounted under the sign-in prompt. */
  session: Session | null;
  /** The session ended (refresh refused or no longer possible); the member must sign in again. */
  expired: boolean;
}

const KEY = "agora.session";
const EMPTY: SessionState = { session: null, expired: false };

let cachedRaw: string | null = null;
let cachedSession: Session | null = null;
let expired = false;
let ended: Session | null = null;
let state: SessionState = EMPTY;
const listeners = new Set<() => void>();

/** True while the session can still be used or renewed. */
function usable(s: Session, now = Date.now()): boolean {
  const accessValid = !s.expiresAt || s.expiresAt > now;
  const canRefresh = !!s.refreshToken && (!s.refreshExpiresAt || s.refreshExpiresAt > now);
  return accessValid || canRefresh;
}

function readStorage(): Session | null {
  if (typeof window === "undefined") return null;
  const raw = window.sessionStorage.getItem(KEY);
  const seen = raw !== null && raw === cachedRaw;
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    try {
      cachedSession = raw ? (JSON.parse(raw) as Session) : null;
    } catch {
      cachedSession = null;
    }
  }
  if (cachedSession && !usable(cachedSession)) {
    // A session this page was using ran out: show the sign-in prompt. One found stale on load is just dropped.
    if (seen) {
      expired = true;
      ended = { kind: cachedSession.kind, userId: cachedSession.userId, accessToken: "" };
      queueMicrotask(emit);
    }
    window.sessionStorage.removeItem(KEY);
    cachedRaw = null;
    cachedSession = null;
  }
  return cachedSession;
}

function emit(): void {
  for (const l of [...listeners]) l();
}

/** The current session, or null. An oidc session whose access token ran out is still returned while it can be
 * refreshed: use `auth/tokens.ts` to get a fresh access token. */
export function getSession(): Session | null {
  return readStorage();
}

/** Stable snapshot for useSyncExternalStore. */
export function getSessionState(): SessionState {
  const s = readStorage() ?? (expired ? ended : null);
  if (s !== state.session || expired !== state.expired) state = { session: s, expired };
  return state;
}

export function getServerSessionState(): SessionState {
  return EMPTY;
}

export function subscribeSession(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function setSession(s: Session): void {
  window.sessionStorage.setItem(KEY, JSON.stringify(s));
  expired = false;
  ended = null;
  emit();
}

export function clearSession(): void {
  if (typeof window !== "undefined") window.sessionStorage.removeItem(KEY);
  expired = false;
  ended = null;
  emit();
}

/** Drop the tokens and flag the session as ended, so the UI can ask the member to sign in again. */
export function markSessionExpired(): void {
  const s = readStorage() ?? ended;
  ended = s ? { kind: s.kind, userId: s.userId, accessToken: "" } : null;
  if (typeof window !== "undefined") window.sessionStorage.removeItem(KEY);
  expired = true;
  emit();
}

export function isSessionExpired(): boolean {
  return expired;
}

/** Tests: forget the in-memory flags. */
export function resetSessionStoreForTests(): void {
  expired = false;
  ended = null;
  cachedRaw = null;
  cachedSession = null;
  state = EMPTY;
  listeners.clear();
}

/** Dev token: "u_1" or "u_1:moderator,admin" (the API's dev auth accepts roles after a colon). */
export function devSession(userId: string): Session {
  const clean = userId.trim().replace(/[^A-Za-z0-9_.,:-]/g, "");
  return { accessToken: `dev:${clean}`, kind: "dev", userId: clean.split(":")[0] ?? clean };
}

/** Roles carried by the token: dev "dev:<id>:<roles>" or Keycloak realm_access.roles. */
export function sessionRoles(s: Session | null): string[] {
  if (!s) return [];
  if (s.kind === "dev") return (s.accessToken.split(":")[2] ?? "").split(",").filter(Boolean);
  const part = s.accessToken.split(".")[1];
  if (!part) return [];
  try {
    const claims = JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/"))) as { realm_access?: { roles?: string[] } };
    return claims.realm_access?.roles ?? [];
  } catch {
    return [];
  }
}

export function authHeader(s: Session | null): Record<string, string> {
  return s ? { Authorization: `Bearer ${s.accessToken}` } : {};
}
