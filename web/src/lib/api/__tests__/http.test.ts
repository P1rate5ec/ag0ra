import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, buildUrl, http, setMockMode } from "../http";
import { matching, profile, requests, moderation, mastodon } from "..";
import { setSession, devSession } from "@/lib/auth/session";

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockImplementation(async () => new Response(body === undefined ? null : JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fn);
  return fn;
}

describe("http client (network mode)", () => {
  beforeEach(() => setMockMode(false));
  afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); });

  it("builds /v1 URLs with query strings and skips undefined", () => {
    expect(buildUrl("/requests", { box: "incoming", x: undefined })).toBe("http://localhost:8000/v1/requests?box=incoming");
  });

  it("sends the dev bearer token and parses JSON", async () => {
    setSession(devSession("u_1"));
    const f = mockFetch(200, { items: [{ user_id: "u_2" }] });
    const out = await matching.suggestions(5);
    expect(out).toEqual([{ user_id: "u_2" }]);
    const [url, init] = f.mock.calls[0]!;
    expect(url).toBe("http://localhost:8000/v1/matching/suggestions?limit=5");
    expect((init as RequestInit).headers).toMatchObject({ Authorization: "Bearer dev:u_1" });
  });

  it("posts JSON bodies", async () => {
    const f = mockFetch(200, { id: "r1", from_user_id: "u_1", to_user_id: "u_9", note: "hi", status: "pending", created_at: "" });
    const r = await requests.send("u_9", "hi");
    expect(r.to_user.user_id).toBe("u_9");
    const init = f.mock.calls[0]![1] as RequestInit;
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ to_user_id: "u_9", note: "hi" });
  });

  it("encodes path params", async () => {
    const f = mockFetch(200, {});
    await profile.get("a/b");
    expect(f.mock.calls[0]![0]).toBe("http://localhost:8000/v1/profile/a%2Fb");
  });

  it("throws ApiError with the FastAPI detail", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => new Response(JSON.stringify({ detail: "Moderators only" }), { status: 403 })));
    await expect(moderation.queue()).rejects.toMatchObject({ status: 403, message: "Moderators only" });
    await expect(moderation.queue()).rejects.toBeInstanceOf(ApiError);
  });

  it("uses the real moderation and requests paths", async () => {
    const f = mockFetch(200, []);
    await moderation.resolve("rep 1", "remove_content");
    expect(f.mock.calls[0]![0]).toBe("http://localhost:8000/v1/moderation/queue/rep%201/resolve");
    await requests.list("outgoing");
    expect(f.mock.calls[1]![0]).toBe("http://localhost:8000/v1/requests/outgoing");
  });

  it("handles 204", async () => {
    mockFetch(204, undefined);
    await expect(moderation.block("u_3")).resolves.toBeUndefined();
  });

  it("reads the feed through the Agora API, never the feed engine (Kimi M9)", async () => {
    const f = mockFetch(200, { items: [] });
    await mastodon.homeTimeline(10);
    expect(f.mock.calls[0]![0]).toBe("http://localhost:8000/v1/feed/home?limit=10");
  });

  it("never sends the Agora token to another origin (Kimi M9)", async () => {
    setSession(devSession("u_1"));
    const f = mockFetch(200, []);
    await http.get("/timelines/home", undefined, "https://social.example/api/v1");
    const init = f.mock.calls[0]![1] as RequestInit;
    expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
    await http.get("/requests/outgoing");
    expect(((f.mock.calls[1]![1] as RequestInit).headers as Record<string, string>).Authorization).toMatch(/^Bearer /);
  });
});

describe("mock mode", () => {
  beforeEach(async () => { setMockMode(true); (await import("../mock/router")).resetMock(); });
  afterEach(() => setMockMode(null));

  it("never touches the network", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    const s = await matching.suggestions();
    expect(s.length).toBeGreaterThan(0);
    expect(s[0]!.why).toBeTruthy();
    expect(f).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("filters blocked users from suggestions", async () => {
    const before = await matching.suggestions();
    await moderation.block(before[0]!.user_id);
    const after = await matching.suggestions();
    expect(after.map((s) => s.user_id)).not.toContain(before[0]!.user_id);
  });

  it("accepts incoming requests", async () => {
    const inbox = await requests.list("incoming");
    const r = await requests.accept(inbox[0]!.id);
    expect(r.status).toBe("accepted");
  });

  it("returns 404 ApiError for unknown routes", async () => {
    await expect(profile.get("nobody")).rejects.toMatchObject({ status: 404 });
  });
});

describe("adapters", () => {
  beforeEach(async () => { setMockMode(true); (await import("../mock/router")).resetMock(); });
  afterEach(() => setMockMode(null));

  it("account.me merges account, onboarding state and token roles", async () => {
    setSession(devSession("u_ada:moderator"));
    const { account } = await import("..");
    const me = await account.me();
    expect(me).toMatchObject({ user_id: "u_ada", age_confirmed: true, onboarded: true });
    expect(me.roles).toContain("moderator");
  });

  it("requests resolve display names", async () => {
    const inbox = await requests.list("incoming");
    expect(inbox[0]!.from_user.display_name).toBe("Sofía Ramírez");
  });

  it("profile.get fills defaults for hidden fields", async () => {
    const { normalizeProfile } = await import("../profile");
    const p = normalizeProfile({ user_id: "x", display_name: "X" });
    expect(p.fields).toEqual([]);
    expect(p.links).toEqual({});
  });
});
