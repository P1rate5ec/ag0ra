import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { getSession, getSessionState, isSessionExpired, resetSessionStoreForTests, setSession, type Session } from "../session";
import { REFRESH_MARGIN_MS, freshSession, refreshSession, setTokenFetch, startAutoRefresh } from "../tokens";
import { takeReturnTo } from "../returnTo";
import { request, setMockMode, ApiError } from "@/lib/api/http";

function oidc(over: Partial<Session> = {}): Session {
  return {
    accessToken: "at-old", kind: "oidc", userId: "kc-1", idToken: "id-1",
    expiresAt: Date.now() + 300_000, refreshToken: "rt-old", refreshExpiresAt: Date.now() + 1_800_000, ...over,
  };
}

function tokenOk(n = 1) {
  return new Response(JSON.stringify({ access_token: `at-new-${n}`, expires_in: 300, refresh_token: `rt-new-${n}`, refresh_expires_in: 1800 }));
}

function apiJson(status: number, body: unknown = {}) {
  return new Response(JSON.stringify(body), { status });
}

const bearer = (init: RequestInit | undefined) => (init?.headers as Record<string, string>)?.Authorization;

beforeEach(() => {
  resetSessionStoreForTests();
  setMockMode(false);
  window.history.replaceState(null, "", "/groups/g1?tab=notes");
});
afterEach(() => {
  setTokenFetch(null);
  setMockMode(null);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("token refresh (audit H7)", () => {
  it("keeps a valid token without refreshing", async () => {
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession(oidc());
    expect((await freshSession())?.accessToken).toBe("at-old");
    expect(tf).not.toHaveBeenCalled();
  });

  it("refreshes within a minute of expiry and stores the rotated refresh token", async () => {
    const tf = vi.fn().mockResolvedValue(tokenOk());
    setTokenFetch(tf);
    setSession(oidc({ expiresAt: Date.now() + REFRESH_MARGIN_MS - 1_000 }));
    const s = await freshSession();
    expect(s?.accessToken).toBe("at-new-1");
    expect(getSession()?.refreshToken).toBe("rt-new-1");
    expect(getSession()?.idToken).toBe("id-1");
    const body = new URLSearchParams(tf.mock.calls[0]![1].body as string);
    expect(body.get("grant_type")).toBe("refresh_token");
    expect(body.get("refresh_token")).toBe("rt-old");
  });

  it("shares one refresh between concurrent callers", async () => {
    let release: (r: Response) => void = () => undefined;
    const tf = vi.fn().mockImplementation(() => new Promise<Response>((r) => (release = r)));
    setTokenFetch(tf);
    setSession(oidc({ expiresAt: Date.now() + 1_000 }));
    const all = Promise.all([freshSession(), freshSession(), refreshSession(), freshSession()]);
    await Promise.resolve();
    release(tokenOk());
    const out = await all;
    expect(tf).toHaveBeenCalledTimes(1);
    expect(out.map((s) => s?.accessToken)).toEqual(["at-new-1", "at-new-1", "at-new-1", "at-new-1"]);
  });

  it("refreshes ahead of expiry on a timer while the page is open", async () => {
    vi.useFakeTimers();
    const tf = vi.fn().mockResolvedValue(tokenOk());
    setTokenFetch(tf);
    setSession(oidc({ expiresAt: Date.now() + 300_000 }));
    const stop = startAutoRefresh();
    await vi.advanceTimersByTimeAsync(300_000 - REFRESH_MARGIN_MS - 1_000);
    expect(tf).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(tf).toHaveBeenCalledTimes(1);
    expect(getSession()?.accessToken).toBe("at-new-1");
    stop();
  });

  it("keeps the session when Keycloak cannot be reached", async () => {
    setTokenFetch(vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    setSession(oidc({ expiresAt: Date.now() + 10_000 }));
    expect((await freshSession())?.accessToken).toBe("at-old");
    expect(isSessionExpired()).toBe(false);
  });

  it("ends the session, saves the return path and keeps the screen mounted when Keycloak refuses", async () => {
    setTokenFetch(vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: "invalid_grant" }), { status: 400 })));
    setSession(oidc({ expiresAt: Date.now() + 10_000 }));
    expect(await refreshSession()).toBeNull();
    expect(isSessionExpired()).toBe(true);
    expect(getSession()).toBeNull();
    expect(takeReturnTo("/x")).toBe("/groups/g1?tab=notes");
    // The context keeps the ended session (without tokens) so AppShell does not tear the page down.
    const st = getSessionState();
    expect(st.expired).toBe(true);
    expect(st.session?.userId).toBe("kc-1");
    expect(st.session?.accessToken).toBe("");
  });

  it("ends the session when the refresh token itself has expired", async () => {
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession(oidc({ expiresAt: Date.now() - 1, refreshExpiresAt: Date.now() + 5 }));
    getSession(); // the page was using it
    await new Promise((r) => setTimeout(r, 10));
    expect(getSession()).toBeNull();
    await Promise.resolve();
    expect(getSessionState().expired).toBe(true);
    expect(tf).not.toHaveBeenCalled();
  });
});

describe("http client 401 handling (audit H7)", () => {
  it("on 401 refreshes once and retries once with the new token", async () => {
    setTokenFetch(vi.fn().mockResolvedValue(tokenOk()));
    setSession(oidc());
    const api = vi.fn().mockResolvedValueOnce(apiJson(401, { detail: "expired" })).mockResolvedValueOnce(apiJson(200, { ok: 1 }));
    vi.stubGlobal("fetch", api);
    expect(await request("GET", "/account/me")).toEqual({ ok: 1 });
    expect(api).toHaveBeenCalledTimes(2);
    expect(bearer(api.mock.calls[0]![1])).toBe("Bearer at-old");
    expect(bearer(api.mock.calls[1]![1])).toBe("Bearer at-new-1");
    expect(isSessionExpired()).toBe(false);
  });

  it("a second 401 after a good refresh ends the session (no loop)", async () => {
    setTokenFetch(vi.fn().mockResolvedValue(tokenOk()));
    setSession(oidc());
    const api = vi.fn().mockImplementation(async () => apiJson(401, { detail: "nope" }));
    vi.stubGlobal("fetch", api);
    await expect(request("GET", "/account/me")).rejects.toMatchObject({ status: 401 });
    expect(api).toHaveBeenCalledTimes(2);
    expect(isSessionExpired()).toBe(true);
  });

  it("refresh refused after a 401: session ends, return path saved, later calls fail fast", async () => {
    const tf = vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: "invalid_grant" }), { status: 400 }));
    setTokenFetch(tf);
    setSession(oidc());
    const api = vi.fn().mockImplementation(async () => apiJson(401));
    vi.stubGlobal("fetch", api);
    await expect(request("GET", "/groups/g1")).rejects.toBeInstanceOf(ApiError);
    expect(isSessionExpired()).toBe(true);
    expect(takeReturnTo("/x")).toBe("/groups/g1?tab=notes");
    await expect(request("GET", "/groups/g1")).rejects.toMatchObject({ status: 401 });
    expect(api).toHaveBeenCalledTimes(1);
    expect(tf).toHaveBeenCalledTimes(1);
  });

  it("concurrent 401s share one refresh", async () => {
    const tf = vi.fn().mockResolvedValue(tokenOk());
    setTokenFetch(tf);
    setSession(oidc());
    const api = vi.fn().mockImplementation(async (_u: string, init: RequestInit) =>
      bearer(init) === "Bearer at-old" ? apiJson(401) : apiJson(200, { ok: 1 }));
    vi.stubGlobal("fetch", api);
    const out = await Promise.all([request("GET", "/a"), request("GET", "/b"), request("GET", "/c")]);
    expect(out).toEqual([{ ok: 1 }, { ok: 1 }, { ok: 1 }]);
    expect(tf).toHaveBeenCalledTimes(1);
  });

  it("a 401 reauth_required (export, instant delete, vault key) neither refreshes nor ends the session (audit N16)", async () => {
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession(oidc());
    const api = vi.fn().mockImplementation(async () => apiJson(401, { detail: { code: "reauth_required", max_age: 300 } }));
    vi.stubGlobal("fetch", api);
    await expect(request("POST", "/account/export")).rejects.toMatchObject({ status: 401, detail: { code: "reauth_required" } });
    expect(api).toHaveBeenCalledTimes(1);
    expect(tf).not.toHaveBeenCalled();
    expect(isSessionExpired()).toBe(false);
  });

  it("a 401 from another server (Mastodon) does not refresh or end the session", async () => {
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession(oidc());
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => apiJson(401)));
    await expect(request("GET", "/timelines/home", { baseUrl: "http://social" })).rejects.toMatchObject({ status: 401 });
    expect(tf).not.toHaveBeenCalled();
    expect(isSessionExpired()).toBe(false);
  });

  it("dev sessions are sent as before and never refreshed", async () => {
    const tf = vi.fn();
    setTokenFetch(tf);
    setSession({ accessToken: "dev:u_1", kind: "dev", userId: "u_1" });
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => apiJson(401)));
    await expect(request("GET", "/x")).rejects.toMatchObject({ status: 401 });
    expect(tf).not.toHaveBeenCalled();
  });
});
