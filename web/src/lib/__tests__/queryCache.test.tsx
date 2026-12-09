import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useApi, useQuery } from "../useApi";
import { clearQueryCache, invalidate } from "../queryCache";
import { clearSession, devSession, setSession } from "../auth/session";

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

/** A fake endpoint: every call is recorded with its signal and answered by hand. */
function endpoint<T>() {
  const calls: { d: ReturnType<typeof deferred<T>>; signal: AbortSignal }[] = [];
  const fn = (signal: AbortSignal) => { const d = deferred<T>(); calls.push({ d, signal }); return d.promise; };
  return { calls, fn };
}

beforeEach(() => { clearQueryCache(); setSession(devSession("u_a")); });
afterEach(() => { clearQueryCache(); clearSession(); });

describe("useApi with a key (Kimi V1 phase 2 item 8)", () => {
  it("deduplicates: two screens with the same key make one request", async () => {
    const ep = endpoint<string>();
    const a = renderHook(() => useQuery(["me"], ep.fn));
    const b = renderHook(() => useQuery(["me"], ep.fn));
    expect(ep.calls).toHaveLength(1);
    await act(async () => ep.calls[0]!.d.resolve("Ada"));
    expect(a.result.current.data).toBe("Ada");
    expect(b.result.current.data).toBe("Ada");
  });

  it("one screen leaving does not cancel the shared request; the last one leaving does", () => {
    const ep = endpoint<string>();
    const a = renderHook(() => useQuery(["groups"], ep.fn));
    const b = renderHook(() => useQuery(["groups"], ep.fn));
    a.unmount();
    expect(ep.calls[0]!.signal.aborted).toBe(false);
    b.unmount();
    expect(ep.calls[0]!.signal.aborted).toBe(true);
  });

  it("shows cached data at once on the next visit: not pending; fresh data needs no request", async () => {
    const ep = endpoint<number>();
    const first = renderHook(() => useQuery(["n"], ep.fn));
    await act(async () => ep.calls[0]!.d.resolve(1));
    first.unmount();
    const again = renderHook(() => useQuery(["n"], ep.fn));
    expect(again.result.current.data).toBe(1);
    expect(again.result.current.isPending).toBe(false);
    expect(again.result.current.isFetching).toBe(false);
    expect(ep.calls).toHaveLength(1);
  });

  it("stale cached data shows while it refetches: isPending false, isFetching true", async () => {
    const ep = endpoint<number>();
    const first = renderHook(() => useQuery(["n"], ep.fn, { staleMs: 0 }));
    await act(async () => ep.calls[0]!.d.resolve(1));
    first.unmount();
    const again = renderHook(() => useQuery(["n"], ep.fn, { staleMs: 0 }));
    expect(again.result.current.data).toBe(1);
    expect(again.result.current.isPending).toBe(false);
    expect(again.result.current.isFetching).toBe(true);
    await act(async () => ep.calls[1]!.d.resolve(2));
    expect(again.result.current.data).toBe(2);
    expect(again.result.current.isFetching).toBe(false);
  });

  it("invalidate refetches every screen showing a matching key, quietly", async () => {
    const reqs = endpoint<string[]>();
    const other = endpoint<string>();
    const list = renderHook(() => useQuery(["requests", "incoming"], reqs.fn));
    const unrelated = renderHook(() => useQuery(["groups"], other.fn));
    await act(async () => reqs.calls[0]!.d.resolve(["r1"]));
    await act(async () => other.calls[0]!.d.resolve("g"));
    act(() => invalidate(["requests"]));
    await waitFor(() => expect(reqs.calls).toHaveLength(2));
    expect(other.calls).toHaveLength(1);
    expect(list.result.current.data).toEqual(["r1"]);  // still on screen while refreshing
    expect(list.result.current.isFetching).toBe(true);
    expect(list.result.current.isPending).toBe(false);
    await act(async () => reqs.calls[1]!.d.resolve([]));
    expect(list.result.current.data).toEqual([]);
    expect(unrelated.result.current.data).toBe("g");
  });

  it("an invalidated key is refetched on the next visit even if young", async () => {
    const ep = endpoint<number>();
    const first = renderHook(() => useQuery(["x"], ep.fn));
    await act(async () => ep.calls[0]!.d.resolve(1));
    first.unmount();
    invalidate(["x"]);
    const again = renderHook(() => useQuery(["x"], ep.fn));
    expect(again.result.current.data).toBe(1);
    expect(ep.calls).toHaveLength(2);
  });

  it("a key change never shows the previous record and ignores its late answer", async () => {
    const ep = endpoint<string>();
    const h = renderHook(({ id }) => useQuery(["profile", id], ep.fn), { initialProps: { id: "a" } });
    h.rerender({ id: "b" });
    expect(ep.calls[0]!.signal.aborted).toBe(true);
    expect(h.result.current.data).toBeUndefined();
    expect(h.result.current.isPending).toBe(true);
    await act(async () => ep.calls[1]!.d.resolve("B"));
    await act(async () => ep.calls[0]!.d.resolve("A"));
    expect(h.result.current.data).toBe("B");
  });

  it("setData updates the cache for the next visit", async () => {
    const ep = endpoint<string>();
    const h = renderHook(() => useQuery(["p"], ep.fn));
    await act(async () => ep.calls[0]!.d.resolve("old"));
    act(() => h.result.current.setData("new"));
    h.unmount();
    const again = renderHook(() => useQuery(["p"], ep.fn));
    expect(again.result.current.data).toBe("new");
  });

  it("another member signing in never sees the previous member's cached data", async () => {
    const ep = endpoint<string>();
    const h = renderHook(() => useQuery(["me"], ep.fn));
    await act(async () => ep.calls[0]!.d.resolve("Ada's data"));
    h.unmount();
    act(() => setSession(devSession("u_b")));
    const next = renderHook(() => useQuery(["me"], ep.fn));
    expect(next.result.current.data).toBeUndefined();
    expect(next.result.current.isPending).toBe(true);
    expect(ep.calls).toHaveLength(2);
  });

  it("recovers from an error on reload, and keyless useApi still has no cache", async () => {
    const ep = endpoint<string>();
    const h = renderHook(() => useQuery(["e"], ep.fn));
    await act(async () => ep.calls[0]!.d.reject(new Error("down")));
    expect(h.result.current.error).toBe("down");
    act(() => h.result.current.reload());
    await waitFor(() => expect(ep.calls).toHaveLength(2));
    await act(async () => ep.calls[1]!.d.resolve("ok"));
    expect(h.result.current.error).toBeNull();
    const plain = endpoint<string>();
    const p1 = renderHook(() => useApi(plain.fn, []));
    await act(async () => plain.calls[0]!.d.resolve("x"));
    p1.unmount();
    renderHook(() => useApi(plain.fn, []));
    expect(plain.calls).toHaveLength(2);
  });
});
