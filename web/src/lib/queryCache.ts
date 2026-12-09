/**
 * Shared query cache behind `useApi` when a call site gives a key (Kimi V1 plan phase 2 item 8, audit M8).
 *
 * Why this and not TanStack Query: 56 screens already use `useApi` (abort on supersede/unmount, quiet reload, the
 * `<Async>` contract). Adding keys to the same hook gives the core screens deduplication, a cache that survives
 * navigation, invalidation after mutations and accurate pending/fetching states, with no new dependency, no provider
 * to mount, and no second data-fetching style for the screens that do not need a key. See docs/ASSUMPTIONS.md.
 *
 * - Keys are arrays (`["requests", "incoming"]`); invalidation matches by prefix (`invalidate(["requests"])`).
 * - Entries are scoped to the signed-in user (the session's user id is part of the stored key) and the whole cache
 *   is dropped when the user changes or signs out, so one member's data never shows to the next one in the tab.
 * - Deduplication: callers of the same key while a request is in flight share it. The shared request is aborted
 *   only when every caller has gone (refcount), so one screen leaving does not cancel another's data.
 */
import { getSession, subscribeSession } from "@/lib/auth/session";
import { withSignal } from "@/lib/api/http";

export type QueryKey = readonly unknown[];

interface Inflight {
  promise: Promise<unknown>;
  controller: AbortController;
  refs: number;
}

interface Entry {
  data?: unknown;
  has: boolean;
  /** When the data arrived (ms); 0 = invalidated. */
  at: number;
  inflight?: Inflight;
  listeners: Set<() => void>;
}

const entries = new Map<string, Entry>();
let owner: string | null | undefined;

function scope(): string {
  const user = (typeof window !== "undefined" ? getSession()?.userId : null) ?? "";
  if (owner !== undefined && owner !== user) clearQueryCache();
  owner = user;
  return user;
}

let watching = false;
function watchSession(): void {
  if (watching || typeof window === "undefined") return;
  watching = true;
  subscribeSession(() => {
    const user = getSession()?.userId ?? "";
    if (owner !== undefined && owner !== user) clearQueryCache();
  });
}

export function keyString(key: QueryKey): string {
  return JSON.stringify(key);
}

function entry(k: string): Entry {
  let e = entries.get(k);
  if (!e) {
    e = { has: false, at: 0, listeners: new Set() };
    entries.set(k, e);
  }
  return e;
}

function storeKey(key: QueryKey): string {
  watchSession();
  return `${scope()}\u0000${keyString(key)}`;
}

/** Cached data for a key, if any (`fresh` = not invalidated and younger than `staleMs`). */
export function peek<T>(key: QueryKey, staleMs: number): { has: boolean; data?: T; fresh: boolean } {
  const e = entries.get(storeKey(key));
  if (!e?.has) return { has: false, fresh: false };
  return { has: true, data: e.data as T, fresh: e.at > 0 && Date.now() - e.at < staleMs };
}

/** Start (or join) the request for a key. `release()` leaves it; the last caller to leave aborts it. */
export function fetchShared<T>(key: QueryKey, fn: (signal: AbortSignal) => Promise<T>): { promise: Promise<T>; release: () => void } {
  const k = storeKey(key);
  const e = entry(k);
  let inf = e.inflight;
  if (!inf) {
    const controller = new AbortController();
    let p: Promise<T>;
    try {
      p = withSignal(controller.signal, () => fn(controller.signal));
    } catch (err) {
      p = Promise.reject(err);
    }
    const created: Inflight = { promise: p, controller, refs: 0 };
    inf = created;
    e.inflight = created;
    p.then((d) => {
      if (e.inflight !== created || controller.signal.aborted) return;
      e.data = d;
      e.has = true;
      e.at = Date.now();
    }, () => undefined).finally(() => {
      if (e.inflight === created) e.inflight = undefined;
    });
  }
  const mine = inf;
  mine.refs += 1;
  let left = false;
  return {
    promise: mine.promise as Promise<T>,
    release: () => {
      if (left) return;
      left = true;
      mine.refs -= 1;
      if (mine.refs <= 0) {
        mine.controller.abort();
        if (e.inflight === mine) e.inflight = undefined;
      }
    },
  };
}

/** Write data for a key (an optimistic or server-confirmed local update) without fetching. */
export function setQueryData<T>(key: QueryKey, data: T): void {
  const e = entry(storeKey(key));
  // A request still in flight is detached (its answer is not stored over this one); its callers still get it.
  e.inflight = undefined;
  e.data = data;
  e.has = true;
  e.at = Date.now();
}

/** Subscribe to invalidations of one key. */
export function subscribeKey(key: QueryKey, listener: () => void): () => void {
  const e = entry(storeKey(key));
  e.listeners.add(listener);
  return () => e.listeners.delete(listener);
}

function startsWith(full: unknown[], prefix: QueryKey): boolean {
  return prefix.length <= full.length && prefix.every((p, i) => keyString([p]) === keyString([full[i]]));
}

/** Mark every key that starts with `prefix` stale; screens showing one refetch it quietly (data stays on screen). */
export function invalidate(...prefixes: QueryKey[]): void {
  for (const [k, e] of entries) {
    const full = JSON.parse(k.slice(k.indexOf("\u0000") + 1)) as unknown[];
    if (!prefixes.some((p) => startsWith(full, p))) continue;
    e.at = 0;
    for (const l of [...e.listeners]) l();
  }
}

/** Drop everything (sign-out, another member signing in). In-flight requests are aborted. */
export function clearQueryCache(): void {
  for (const e of entries.values()) e.inflight?.controller.abort();
  entries.clear();
  owner = undefined;
}
