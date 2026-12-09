// Review R5 (two tabs sharing a single-use refresh token) and R7 (a refused refresh ends only the session it
// refreshed). The "other tab" is a second BroadcastChannel on the same name, as a duplicated tab would open.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getSession, isSessionExpired, resetSessionStoreForTests, setSession, type Session } from "../session";
import { refreshSession, setTokenFetch, startAutoRefresh } from "../tokens";
import { resetCrossTabForTests, setLocksForTests } from "../crossTab";

function oidc(over: Partial<Session> = {}): Session {
  return {
    accessToken: "at-old", kind: "oidc", userId: "kc-1", idToken: "id-1",
    expiresAt: Date.now() + 30_000, refreshToken: "rt-old", refreshExpiresAt: Date.now() + 1_800_000, ...over,
  };
}
const refused = () => new Response(JSON.stringify({ error: "invalid_grant" }), { status: 400 });
const ok = (n: number) => new Response(JSON.stringify({ access_token: `at-${n}`, expires_in: 300, refresh_token: `rt-${n}`, refresh_expires_in: 1800 }));

let other: BroadcastChannel;
beforeEach(() => {
  resetSessionStoreForTests();
  resetCrossTabForTests();
  other = new BroadcastChannel("agora.auth");
});
afterEach(() => {
  other.close();
  resetCrossTabForTests();
  setTokenFetch(null);
});

const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));

describe("cross-tab refresh (review R5)", () => {
  it("publishes the new tokens with the refresh token they replaced", async () => {
    const seen: unknown[] = [];
    other.onmessage = (e) => seen.push(e.data);
    setTokenFetch(vi.fn().mockResolvedValue(ok(1)));
    setSession(oidc());
    await refreshSession();
    await tick();
    expect(seen).toHaveLength(1);
    expect(seen[0]).toMatchObject({ type: "refreshed", prev: "rt-old", session: { accessToken: "at-1", refreshToken: "rt-1", userId: "kc-1" } });
  });

  it("a tab holding the same refresh token adopts tokens another tab published, without refreshing", async () => {
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession(oidc());
    const stop = startAutoRefresh();
    other.postMessage({ type: "refreshed", prev: "rt-old", session: oidc({ accessToken: "at-9", refreshToken: "rt-9", expiresAt: Date.now() + 300_000 }) });
    await tick();
    stop();
    expect(getSession()?.accessToken).toBe("at-9");
    expect(getSession()?.refreshToken).toBe("rt-9");
    expect(tf).not.toHaveBeenCalled();
  });

  it("ignores tokens for another refresh token or another member", async () => {
    setSession(oidc());
    const stop = startAutoRefresh();
    other.postMessage({ type: "refreshed", prev: "rt-unrelated", session: oidc({ accessToken: "at-x", refreshToken: "rt-x" }) });
    other.postMessage({ type: "refreshed", prev: "rt-old", session: oidc({ accessToken: "at-y", refreshToken: "rt-y", userId: "kc-2" }) });
    other.postMessage({ type: "refreshed", prev: "rt-old", session: { accessToken: 5 } });
    await tick();
    stop();
    expect(getSession()?.accessToken).toBe("at-old");
  });

  it("refused (invalid_grant) because the other tab used the token first: adopts its tokens, stays signed in", async () => {
    setTokenFetch(vi.fn().mockImplementation(async () => {
      // The other tab won the race and publishes its result just after our refusal.
      setTimeout(() => other.postMessage({ type: "refreshed", prev: "rt-old", session: oidc({ accessToken: "at-7", refreshToken: "rt-7", expiresAt: Date.now() + 300_000 }) }), 100);
      return refused();
    }));
    setSession(oidc());
    const s = await refreshSession();
    expect(s?.accessToken).toBe("at-7");
    expect(isSessionExpired()).toBe(false);
  });

  it("refused and no tab publishes anything: the session ends (after a short wait)", async () => {
    setTokenFetch(vi.fn().mockResolvedValue(refused()));
    setSession(oidc());
    expect(await refreshSession()).toBeNull();
    expect(isSessionExpired()).toBe(true);
  });

  it("with Web Locks, refreshes run one at a time and the waiting tab skips its refresh once it adopted", async () => {
    let held: Promise<unknown> = Promise.resolve();
    const names: string[] = [];
    setLocksForTests({
      request<T>(name: string, cb: () => Promise<T>): Promise<T> {
        names.push(name);
        const run = held.then(() => cb());
        held = run.catch(() => undefined);
        return run;
      },
    });
    // The other tab holds the lock while it refreshes; it publishes before releasing.
    let release: () => void = () => undefined;
    held = new Promise<void>((r) => { release = r; });
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession(oidc());
    const mine = refreshSession();
    other.postMessage({ type: "refreshed", prev: "rt-old", session: oidc({ accessToken: "at-5", refreshToken: "rt-5", expiresAt: Date.now() + 300_000 }) });
    await tick();
    release();
    expect((await mine)?.accessToken).toBe("at-5");
    expect(tf).not.toHaveBeenCalled();
    expect(names).toEqual(["agora.auth.refresh"]);
  });
});

describe("a refused refresh ends only its own session (review R7)", () => {
  it("a new sign-in during the refresh is left alone", async () => {
    setTokenFetch(vi.fn().mockImplementation(async () => {
      setSession(oidc({ accessToken: "at-fresh-signin", refreshToken: "rt-fresh-signin" }));
      return refused();
    }));
    setSession(oidc());
    const s = await refreshSession();
    expect(s?.accessToken).toBe("at-fresh-signin");
    expect(isSessionExpired()).toBe(false);
  });
});
