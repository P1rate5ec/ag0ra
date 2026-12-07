import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fillBody, fillPath, isFeatureDisabled, tools, toItems } from "../tools";
import { ApiError, setMockMode } from "../http";
import { resetMock } from "../mock/router";
import { FEATURES } from "@/lib/features";

describe("tools helpers", () => {
  it("fills and encodes path vars, refuses missing ones", () => {
    expect(fillPath("/ledger/groups/{group_id}/summary", { group_id: "g 1" })).toBe("/ledger/groups/g%201/summary");
    expect(() => fillPath("/x/{id}", {})).toThrow(/id/);
  });
  it("normalises list shapes", () => {
    expect(toItems([{ id: "a" }])).toHaveLength(1);
    expect(toItems({ items: [{ id: "a" }, { id: "b" }] })).toHaveLength(2);
    expect(toItems({ deals: [{ id: "a" }], count: 1 })).toHaveLength(1);
    expect(toItems({ a: 1 })).toEqual([]);
  });
  it("fills body placeholders", () => {
    expect(fillBody({ bot_id: "{id}", n: 1, l: ["{group_id}"] }, { id: "b1", group_id: "g1" })).toEqual({ bot_id: "b1", n: 1, l: ["g1"] });
  });
  it("detects feature-flag 404s", () => {
    expect(isFeatureDisabled(new ApiError(404, "feature not enabled"))).toBe(true);
    expect(isFeatureDisabled(new ApiError(404, "Not found"))).toBe(false);
  });
});

describe("tools against the network", () => {
  beforeEach(() => setMockMode(false));
  afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); });
  it("enabled() is false only for feature-not-enabled", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "feature not enabled" }), { status: 404 })));
    expect(await tools.enabled("/tally/questions")).toBe(false);
    vi.stubGlobal("fetch", vi.fn(async () => new Response("[]", { status: 200 })));
    expect(await tools.enabled("/tally/questions")).toBe(true);
  });
  it("sends POST bodies to /v1 paths", async () => {
    const f = vi.fn<(u: string, i?: RequestInit) => Promise<Response>>(async () => new Response("{}", { status: 201 }));
    vi.stubGlobal("fetch", f);
    await tools.send("POST", "/missingpiece/requests", { title: "x" });
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/missingpiece\/requests$/);
    expect(JSON.parse(String(f.mock.calls[0]![1]!.body))).toEqual({ title: "x" });
  });
});

describe("generic mock covers every registered list path", () => {
  beforeEach(() => { setMockMode(true); resetMock(); });
  afterEach(() => setMockMode(null));
  it("every section list renders in mock mode", async () => {
    for (const f of FEATURES) for (const s of f.sections) {
      if (!s.list) continue;
      const p = fillPath(s.list, { group_id: "g_lab" });
      // A single record may not exist yet (404, shown as empty by the screen), e.g. /profile/persona.
      const got = s.single ? tools.get(p).catch((e) => (e?.status === 404 ? {} : Promise.reject(e))) : tools.get(p);
      await expect(got, `${f.slug} ${p}`).resolves.toBeDefined();
    }
  });
  it("create appends to the list (including body-scoped group lists)", async () => {
    await tools.send("POST", "/missingpiece/requests", { title: "Need a statistician" });
    expect((await tools.list("/missingpiece/requests/mine")).map((i) => i.title)).toContain("Need a statistician");
    await tools.send("POST", "/ledger/contributions", { group_id: "g_lab", subject_id: "p", kind: "code" });
    expect(await tools.list("/ledger/groups/g_lab/contributions")).toHaveLength(1);
  });
});
