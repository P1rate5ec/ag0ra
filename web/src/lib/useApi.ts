"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { isAbortError, withSignal } from "@/lib/api/http";
import { fetchShared, keyString, peek, setQueryData, subscribeKey, type QueryKey } from "@/lib/queryCache";

export interface ApiState<T> {
  data: T | undefined;
  error: string | null;
  /** No data to show yet for the current deps/key (first load, or a new route with nothing cached). */
  loading: boolean;
  /** True while any request is in flight, including a quiet `reload()` (where `loading` stays false). */
  fetching: boolean;
  /** Same as `loading` (TanStack-style name). */
  isPending: boolean;
  /** Same as `fetching` (TanStack-style name). */
  isFetching: boolean;
  reload: () => void;
  setData: (d: T) => void;
}

export interface ApiOptions {
  /** Cache key. With a key: callers of the same key share one request (deduplication), the answer is cached for
   * the signed-in member and shown at once on the next visit (then refreshed quietly when older than `staleMs`),
   * and `invalidate([...prefix])` after a mutation refreshes every screen showing it. Without one: no cache. */
  key?: QueryKey;
  /** How long cached data counts as fresh (ms). Default 30 s. */
  staleMs?: number;
}

/** Load data from an API call on mount (and when deps change).
 *
 * Audit M12: when the deps change (another group, person or route) the previous data is cleared and `loading` is
 * true again, so the old record never shows under the new route, and results of requests that were superseded are
 * ignored. `reload()` refetches the same record quietly: data, error and `loading` stay as they are until the answer
 * comes (screens render through `<Async>`, which would unmount their children, and any status message, on loading).
 *
 * Audit Kimi M8: every run gets its own AbortController. A dependency change, a `reload()`, `setData()` or unmount
 * aborts the request in flight, so superseded network work is cancelled, not just ignored. `fn` receives the signal;
 * requests it starts synchronously also pick it up through `withSignal` without passing it. `fetching` reports any
 * request in flight. With `opts.key` (Kimi V1 phase 2 item 8): deduplication, cache and invalidation; see queryCache.ts.
 * The key is part of the deps: a new key is a new record. */
export function useApi<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[] = [], opts: ApiOptions = {}): ApiState<T> {
  const key = opts.key;
  const keyStr = key ? keyString(key) : "";
  const staleMs = opts.staleMs ?? 30_000;
  const [data, setDataState] = useState<T | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [fetching, setFetching] = useState(true);
  const controller = useRef<(() => void) | null>(null);
  const [tick, setTick] = useState(0);
  const force = useRef(false);
  const requestId = useRef(0);
  const lastDeps = useRef<unknown[] | null>(null);
  const allDeps = [keyStr, ...deps];

  useEffect(() => {
    const id = ++requestId.current;
    const prev = lastDeps.current;
    const depsChanged = prev === null || prev.length !== allDeps.length || prev.some((d, i) => !Object.is(d, allDeps[i]));
    lastDeps.current = allDeps;
    const forced = force.current;
    force.current = false;
    let cached: { has: boolean; data?: T; fresh: boolean } = { has: false, fresh: false };
    if (key) cached = peek<T>(key, staleMs);
    if (depsChanged) {
      // A new record: never show the previous one. Show the cached copy of the new one, if any, at once.
      setDataState(cached.has ? cached.data : undefined);
      setError(null);
      setLoading(!cached.has);
      setFetching(true);
    }
    if (key && cached.fresh && !forced && depsChanged) {
      setFetching(false);
      return;
    }
    let alive = true;
    let p: Promise<T>;
    let cancel: () => void;
    if (key) {
      const shared = fetchShared<T>(key, fn);
      p = shared.promise;
      cancel = shared.release;
    } else {
      const ctrl = new AbortController();
      cancel = () => ctrl.abort();
      try {
        p = withSignal(ctrl.signal, () => fn(ctrl.signal));
      } catch (e) {
        p = Promise.reject(e);
      }
    }
    controller.current = cancel;
    const current = () => alive && id === requestId.current;
    p
      .then((d) => {
        if (current()) { setDataState(d); setError(null); }
      })
      .catch((e: unknown) => {
        // A shared request cancelled under us (sign-out cleared the cache) is not an error to show.
        if (current() && !isAbortError(e)) setError(e instanceof Error ? e.message : "Something went wrong");
      })
      .finally(() => {
        if (current()) { setLoading(false); setFetching(false); }
      });
    return () => {
      // A newer effect run (or unmount) supersedes this request: cancel it (a shared one: leave it).
      alive = false;
      cancel();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...allDeps]);

  const reload = useCallback(() => {
    force.current = true;
    setFetching(true);
    setTick((t) => t + 1);
  }, []);

  // Another screen changed this record (invalidate): refetch quietly.
  useEffect(() => {
    if (!key) return;
    return subscribeKey(key, reload);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keyStr, reload]);

  // A local update wins over a fetch still in flight.
  const setData = useCallback((d: T) => {
    requestId.current++;
    controller.current?.();
    if (key) setQueryData(key, d);
    setDataState(d);
    setError(null);
    setLoading(false);
    setFetching(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keyStr]);
  return { data, error, loading, fetching, isPending: loading, isFetching: fetching, reload, setData };
}

/** `useApi` with a cache key; the key is also the dependency list. */
export function useQuery<T>(key: QueryKey, fn: (signal: AbortSignal) => Promise<T>, opts: Omit<ApiOptions, "key"> = {}): ApiState<T> {
  return useApi(fn, [], { ...opts, key });
}
