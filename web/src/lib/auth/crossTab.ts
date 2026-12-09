/**
 * Cross-tab coordination of the single-use refresh token (independent review R5).
 *
 * A duplicated tab starts with a copy of this tab's sessionStorage, so both tabs hold the same refresh token. Keycloak
 * rotates refresh tokens and accepts each one once (`refreshTokenMaxReuse: 0`): if both tabs refreshed, the second
 * would be refused and that tab signed out, every ~5 minutes. So:
 * - refreshes run one at a time across tabs, under a Web Lock (`navigator.locks`, every current browser);
 * - the tab that refreshed publishes `{ prev, session }` on a BroadcastChannel; any tab whose session still holds
 *   `prev` adopts the new session instead of refreshing itself;
 * - when Keycloak refuses a refresh, the caller first checks (and waits briefly) for tokens another tab published for
 *   the same refresh token; only when none come is the session ended. Without Web Locks this check is the whole
 *   coordination (the BroadcastChannel fallback).
 * The channel is same-origin only: it exposes nothing that page script could not already read from sessionStorage.
 * Nothing here is logged.
 */
import type { Session } from "./session";

const CHANNEL = "agora.auth";
const LOCK = "agora.auth.refresh";
/** How long a refused refresh waits for another tab's tokens before the session is ended. */
export const ADOPT_WAIT_MS = 1_500;

export interface Published {
  /** The refresh token the new session replaced. */
  prev: string;
  session: Session;
}

interface LockManagerLike {
  request<T>(name: string, cb: () => Promise<T>): Promise<T>;
}

let channel: BroadcastChannel | null = null;
let latest: Published | null = null;
let onPublished: ((p: Published) => void) | null = null;
const waiters = new Set<(p: Published) => void>();
let locksOverride: LockManagerLike | null | undefined;

function valid(m: unknown): m is Published & { type: "refreshed" } {
  if (!m || typeof m !== "object") return false;
  const o = m as Record<string, unknown>;
  const s = o["session"] as Record<string, unknown> | undefined;
  return o["type"] === "refreshed" && typeof o["prev"] === "string" && !!s && typeof s["accessToken"] === "string"
    && typeof s["userId"] === "string" && s["kind"] === "oidc";
}

function receive(m: unknown): void {
  if (!valid(m)) return;
  latest = { prev: m.prev, session: m.session };
  onPublished?.(latest);
  for (const w of [...waiters]) w(latest);
}

function ensureChannel(): BroadcastChannel | null {
  if (channel) return channel;
  if (typeof BroadcastChannel === "undefined") return null;
  channel = new BroadcastChannel(CHANNEL);
  channel.onmessage = (e: MessageEvent) => receive(e.data);
  return channel;
}

/** Start listening for tokens other tabs publish; `adopt` is called for each (it decides whether they apply). */
export function listenCrossTab(adopt: (p: Published) => void): void {
  onPublished = adopt;
  ensureChannel();
}

/** Tell the other tabs about a refresh: tabs still holding `prev` switch to `session`. */
export function publishRefreshed(prev: string, session: Session): void {
  try {
    ensureChannel()?.postMessage({ type: "refreshed", prev, session });
  } catch {
    // Channel closed or unavailable: the other tabs fall back to their own refresh.
  }
}

/** Tokens another tab published for `refreshToken`, if any arrived already. */
export function publishedFor(refreshToken: string): Session | null {
  return latest && latest.prev === refreshToken ? latest.session : null;
}

/** Wait up to `ms` for another tab to publish tokens replacing `refreshToken`. */
export function waitForPublished(refreshToken: string, ms = ADOPT_WAIT_MS): Promise<Session | null> {
  const now = publishedFor(refreshToken);
  if (now || !ensureChannel()) return Promise.resolve(now);
  return new Promise((resolve) => {
    const done = (s: Session | null) => {
      waiters.delete(w);
      clearTimeout(t);
      resolve(s);
    };
    const w = (p: Published) => { if (p.prev === refreshToken) done(p.session); };
    const t = setTimeout(() => done(null), ms);
    waiters.add(w);
  });
}

function locks(): LockManagerLike | null {
  if (locksOverride !== undefined) return locksOverride;
  const l = typeof navigator !== "undefined" ? (navigator as Navigator & { locks?: LockManagerLike }).locks : undefined;
  return l ?? null;
}

/** Run `fn` while holding the cross-tab refresh lock; without Web Locks, run it at once. */
export function withRefreshLock<T>(fn: () => Promise<T>): Promise<T> {
  const l = locks();
  return l ? l.request(LOCK, fn) : fn();
}

/** Tests: use this lock manager (null = none, undefined = the browser's). */
export function setLocksForTests(l: LockManagerLike | null | undefined): void {
  locksOverride = l;
}

/** Tests: close the channel and forget what was received. */
export function resetCrossTabForTests(): void {
  channel?.close();
  channel = null;
  latest = null;
  onPublished = null;
  waiters.clear();
  locksOverride = undefined;
}
