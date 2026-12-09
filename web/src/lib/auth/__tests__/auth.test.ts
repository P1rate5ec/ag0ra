import { describe, expect, it, vi } from "vitest";
import { codeChallenge, randomString } from "../pkce";
import { authHeader, clearSession, devSession, getSession, setSession } from "../session";
import { buildAuthorizeUrl, completeLogin } from "../oidc";

describe("pkce", () => {
  it("computes base64url(SHA-256(verifier))", async () => {
    const { createHash } = await import("node:crypto");
    const v = "test-verifier-0123456789-abcdefghijklmnopqrstuvwxyz";
    expect(await codeChallenge(v)).toBe(createHash("sha256").update(v).digest("base64url"));
  });
  it("makes url-safe random strings", () => {
    expect(randomString()).toMatch(/^[A-Za-z0-9_-]+$/);
  });
});

describe("session", () => {
  it("stores and clears dev sessions", () => {
    const s = devSession(" u_1<script> ");
    expect(s.accessToken).toBe("dev:u_1script");
    setSession(s);
    expect(getSession()?.userId).toBe("u_1script");
    expect(authHeader(getSession())).toEqual({ Authorization: "Bearer dev:u_1script" });
    clearSession();
    expect(getSession()).toBeNull();
  });
  it("drops expired sessions that cannot be refreshed", () => {
    setSession({ accessToken: "x", kind: "oidc", userId: "u", expiresAt: Date.now() - 1 });
    expect(getSession()).toBeNull();
    setSession({ accessToken: "x", kind: "oidc", userId: "u", expiresAt: Date.now() - 1, refreshToken: "r", refreshExpiresAt: Date.now() - 1 });
    expect(getSession()).toBeNull();
  });
  it("keeps an expired access token while the refresh token is valid", () => {
    setSession({ accessToken: "x", kind: "oidc", userId: "u", expiresAt: Date.now() - 1, refreshToken: "r", refreshExpiresAt: Date.now() + 60_000 });
    expect(getSession()?.refreshToken).toBe("r");
  });
});

describe("oidc", () => {
  it("builds an authorize URL with S256 PKCE and state, then exchanges the code", async () => {
    const url = new URL(await buildAuthorizeUrl({ idpHint: "orcid" }));
    expect(url.pathname).toBe("/realms/agora/protocol/openid-connect/auth");
    expect(url.searchParams.get("code_challenge_method")).toBe("S256");
    expect(url.searchParams.get("kc_idp_hint")).toBe("orcid");
    const state = url.searchParams.get("state")!;
    const payload = btoa(JSON.stringify({ sub: "kc-123" }));
    const fetchImpl = vi.fn().mockResolvedValue(new Response(JSON.stringify({ access_token: `h.${payload}.s`, expires_in: 300, refresh_token: "rt-1", refresh_expires_in: 1800 })));
    const s = await completeLogin(new URLSearchParams({ code: "abc", state }), fetchImpl);
    expect(s.userId).toBe("kc-123");
    expect(s.refreshToken).toBe("rt-1");
    expect(getSession()?.refreshToken).toBe("rt-1");
    const body = new URLSearchParams(fetchImpl.mock.calls[0]![1].body as string);
    expect(body.get("code_verifier")).toBeTruthy();
    expect(body.get("grant_type")).toBe("authorization_code");
  });
  it("rejects a state mismatch", async () => {
    await buildAuthorizeUrl();
    await expect(completeLogin(new URLSearchParams({ code: "abc", state: "evil" }))).rejects.toThrow(/state/);
  });
});
