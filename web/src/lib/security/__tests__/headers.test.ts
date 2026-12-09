import { describe, expect, it } from "vitest";
import { buildCsp, connectOriginsFromEnv, makeNonce, mediaOriginsFromEnv, originOf, staticSecurityHeaders } from "../headers";

function directives(csp: string): Record<string, string[]> {
  return Object.fromEntries(csp.split(";").map((d) => d.trim().split(/\s+/)).map(([k, ...v]) => [k!, v]));
}

describe("CSP", () => {
  const prod = directives(buildCsp({ nonce: "abc123", dev: false, connectOrigins: ["https://api.agora.example"] }));

  it("is strict for scripts in production", () => {
    expect(prod["script-src"]).toEqual(["'self'", "'nonce-abc123'", "'strict-dynamic'"]);
    expect(prod["script-src"]).not.toContain("'unsafe-inline'");
    expect(prod["script-src"]).not.toContain("'unsafe-eval'");
    expect(prod["object-src"]).toEqual(["'none'"]);
    expect(prod["base-uri"]).toEqual(["'none'"]);
    expect(prod["frame-ancestors"]).toEqual(["'none'"]);
    expect(prod["style-src-elem"]).toEqual(["'self'", "'nonce-abc123'"]);
    expect(prod["connect-src"]).toEqual(["'self'", "https://api.agora.example"]);
    expect(prod["upgrade-insecure-requests"]).toEqual([]);
  });

  it("adds unsafe-eval only in dev and skips the https upgrade for http origins", () => {
    const dev = directives(buildCsp({ nonce: "n", dev: true, connectOrigins: [] }));
    expect(dev["script-src"]).toContain("'unsafe-eval'");
    const local = directives(buildCsp({ nonce: "n", dev: false, connectOrigins: ["http://localhost:8000"] }));
    expect(local["upgrade-insecure-requests"]).toBeUndefined();
  });

  it("takes connect-src origins from the runtime env, dropping paths and junk", () => {
    expect(connectOriginsFromEnv({
      NEXT_PUBLIC_API_URL: "https://api.agora.example/", NEXT_PUBLIC_OIDC_ISSUER: "https://id.agora.example/realms/agora",
      NEXT_PUBLIC_SOCIAL_URL: "https://social.agora.example", NEXT_PUBLIC_CHAT_URL: "https://chat.agora.example",
    })).toEqual(["https://api.agora.example", "https://id.agora.example"]);
    expect(originOf("javascript:alert(1)")).toBeNull();
    expect(originOf("not a url")).toBeNull();
  });

  it("makes unique 128-bit nonces", () => {
    const a = makeNonce();
    expect(atob(a)).toHaveLength(16);
    expect(makeNonce()).not.toEqual(a);
  });

  it("sends HSTS only in production and denies camera and microphone", () => {
    const keys = (p: boolean) => staticSecurityHeaders(p).map((h) => h.key);
    expect(keys(true)).toContain("Strict-Transport-Security");
    expect(keys(false)).not.toContain("Strict-Transport-Security");
    const h = Object.fromEntries(staticSecurityHeaders(true).map((x) => [x.key, x.value]));
    expect(h["Referrer-Policy"]).toBe("no-referrer");
    expect(h["X-Content-Type-Options"]).toBe("nosniff");
    expect(h["Cross-Origin-Opener-Policy"]).toBe("same-origin");
    expect(h["Permissions-Policy"]).toMatch(/camera=\(\), microphone=\(\)/);
  });
});

describe("post media origins", () => {
  it("lets photos load from the feed server and a separate media host, for images and media only", () => {
    const origins = mediaOriginsFromEnv({ NEXT_PUBLIC_SOCIAL_URL: "https://feed.agora.example/", NEXT_PUBLIC_FEED_MEDIA_URL: "https://files.agora.example/media" });
    expect(origins).toEqual(["https://feed.agora.example", "https://files.agora.example"]);
    const csp = buildCsp({ nonce: "n", dev: false, connectOrigins: [], mediaOrigins: origins });
    expect(csp).toContain("img-src 'self' data: blob: https://feed.agora.example https://files.agora.example");
    expect(csp).toMatch(/script-src [^;]*;/);
    expect(csp.match(/script-src [^;]*/)?.[0]).not.toContain("feed.agora.example");
  });
});
