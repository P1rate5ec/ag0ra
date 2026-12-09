/**
 * Access-token lifecycle for Keycloak sessions (audit H7). Access tokens live 5 minutes, so:
 * - `freshSession()` refreshes when the token has less than REFRESH_MARGIN_MS left, before a request goes out;
 * - every refresh in this tab shares one in-flight promise (refresh tokens rotate and are single-use: two parallel
 *   refreshes with the same token would make Keycloak revoke the session);
 * - `startAutoRefresh()` refreshes ahead of expiry while the page is open, and again when the tab comes back;
 * - when Keycloak refuses the refresh (expired, revoked, session ended) the session is marked expired, the current
 *   path is saved for after sign-in, and the UI asks the member to sign in again (see AuthProvider).
 * Network trouble or a Keycloak 5xx does not end the session: the current token is kept and the call may be retried.
 * - across tabs (review R5, crossTab.ts): refreshes take a Web Lock, the new tokens are published to the other tabs,
 *   and a refused refresh first adopts tokens another tab published for the same refresh token;
 * - a refusal ends the session only if the session that was refreshed is still the current one (review R7).
 */
import { config } from "@/lib/config";
import { listenCrossTab, publishedFor, publishRefreshed, waitForPublished, withRefreshLock, type Published } from "./crossTab";
import { saveReturnTo } from "./returnTo";
import { getSession, markSessionExpired, setSession, subscribeSession, type Session } from "./session";

export const REFRESH_MARGIN_MS = 60_000;

interface TokenResponse {
  access_token: string;
  expires_in?: number;
  refresh_token?: string;
  refresh_expires_in?: number;
  id_token?: string;
}

export function tokenEndpoint(): string {
  return `${config.oidcIssuer}/protocol/openid-connect/token`;
}

/** Build a session from a Keycloak token response, keeping what the response leaves out from `prev`. */
export function sessionFromTokens(tok: TokenResponse, userId: string, prev?: Session | null, now = Date.now()): Session {
  const refreshToken = tok.refresh_token ?? prev?.refreshToken;
  let refreshExpiresAt: number | undefined;
  if (tok.refresh_token) refreshExpiresAt = tok.refresh_expires_in ? now + tok.refresh_expires_in * 1000 : undefined;
  else refreshExpiresAt = prev?.refreshExpiresAt;
  return {
    accessToken: tok.access_token,
    kind: "oidc",
    userId,
    expiresAt: tok.expires_in ? now + tok.expires_in * 1000 : undefined,
    idToken: tok.id_token ?? prev?.idToken,
    refreshToken,
    refreshExpiresAt,
  };
}

/** The session ended: drop tokens, remember where the member was, let the UI prompt for sign-in. */
export function endSession(): void {
  if (typeof window !== "undefined") saveReturnTo(window.location.pathname + window.location.search);
  markSessionExpired();
}

let inflight: Promise<Session | null> | null = null;
let fetchImpl: typeof fetch | null = null;

/** Tests: swap the fetch used for the token endpoint (null = global fetch). */
export function setTokenFetch(f: typeof fetch | null): void {
  fetchImpl = f;
}

/** Switch to tokens another tab published, when this tab still holds the refresh token they replaced. */
function adopt(p: Published): Session | null {
  const current = getSession();
  if (!current || current.kind !== "oidc" || current.refreshToken !== p.prev || current.userId !== p.session.userId) return null;
  setSession(p.session);
  return p.session;
}

/** The session changed (another tab's tokens adopted, sign-out, another sign-in) since `s` was read. */
function superseded(s: Session): boolean {
  const current = getSession();
  return !current || current.refreshToken !== s.refreshToken;
}

async function doRefresh(s: Session): Promise<Session | null> {
  const f = fetchImpl ?? fetch;
  if (!s.refreshToken || (s.refreshExpiresAt && s.refreshExpiresAt <= Date.now())) {
    // Nothing to refresh with: end the session once the access token has run out (the scheduler retries until then).
    if (!s.expiresAt || s.expiresAt <= Date.now()) endSession();
    return null;
  }
  const rt = s.refreshToken;
  // Another tab may already have used this refresh token and published the result.
  const published = publishedFor(rt);
  if (published) return adopt({ prev: rt, session: published }) ?? getSession();
  let res: Response;
  try {
    res = await f(tokenEndpoint(), {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ grant_type: "refresh_token", client_id: config.oidcClientId, refresh_token: rt }).toString(),
    });
  } catch {
    return null; // offline or Keycloak unreachable: keep the session, try again later
  }
  if (res.status >= 500) return null;
  if (!res.ok) {
    // 400 invalid_grant (expired, revoked, reused, session ended) or 401 client problem. A duplicated tab may have
    // used the same single-use token a moment earlier: take its tokens if it publishes them.
    if (superseded(s)) return getSession();
    const other = await waitForPublished(rt);
    if (other) {
      const took = adopt({ prev: rt, session: other });
      if (took) return took;
    }
    // Only the session that was refreshed is ended: a sign-in that happened meanwhile is left alone.
    if (superseded(s)) return getSession();
    endSession();
    return null;
  }
  let tok: TokenResponse;
  try {
    tok = (await res.json()) as TokenResponse;
  } catch {
    return null;
  }
  if (!tok.access_token) return null;
  // Sign-out or another sign-in may have happened while the refresh was in flight.
  if (superseded(s)) return getSession();
  const next = sessionFromTokens(tok, s.userId, s);
  setSession(next);
  publishRefreshed(rt, next);
  return next;
}

/** Refresh now (shared with any refresh already in flight in this tab, one at a time across tabs). Returns the new
 * session, or null when it could not refresh (the session is ended only when Keycloak refused). */
export function refreshSession(): Promise<Session | null> {
  const s = getSession();
  if (!s || s.kind !== "oidc") return Promise.resolve(null);
  listenCrossTab(adopt);
  if (!inflight) {
    inflight = withRefreshLock(() => {
      // While this tab waited for the lock, another tab may have refreshed and this tab adopted its tokens.
      const current = getSession();
      if (!current || current.kind !== "oidc") return Promise.resolve(current);
      if (current.refreshToken !== s.refreshToken && current.expiresAt && !needsRefresh(current)) return Promise.resolve(current);
      return doRefresh(current);
    }).finally(() => {
      inflight = null;
    });
  }
  return inflight;
}

function needsRefresh(s: Session, now = Date.now()): boolean {
  return s.kind === "oidc" && !!s.expiresAt && s.expiresAt - now < REFRESH_MARGIN_MS;
}

/** The session to send with a request, refreshed first when its access token is about to run out. */
export async function freshSession(): Promise<Session | null> {
  const s = getSession();
  if (!s || !needsRefresh(s)) return s;
  const next = await refreshSession();
  if (next) return next;
  // Could not refresh (offline): send the old token while it is still valid; the API decides.
  return getSession();
}

let timer: ReturnType<typeof setTimeout> | null = null;

function schedule(): void {
  if (timer) clearTimeout(timer);
  timer = null;
  const s = getSession();
  if (!s || s.kind !== "oidc" || !s.expiresAt) return;
  const delay = Math.max(s.expiresAt - REFRESH_MARGIN_MS - Date.now(), 0);
  timer = setTimeout(() => {
    timer = null;
    void refreshSession().then((next) => {
      // Refresh failed for a transient reason: try again in 15 s while the token may still work.
      const s2 = getSession();
      if (!next && s2) timer = setTimeout(schedule, Math.min(15_000, Math.max((s2.expiresAt ?? 0) - Date.now() + 50, 5_000)));
    });
  }, delay);
}

/** Keep the session fresh while the page is open. Returns a stop function. */
export function startAutoRefresh(): () => void {
  listenCrossTab(adopt);
  schedule();
  const unsub = subscribeSession(schedule);
  // Background tabs throttle timers: check again when the member comes back.
  const onVisible = () => {
    if (document.visibilityState === "visible") schedule();
  };
  document.addEventListener("visibilitychange", onVisible);
  return () => {
    unsub();
    document.removeEventListener("visibilitychange", onVisible);
    if (timer) clearTimeout(timer);
    timer = null;
  };
}
