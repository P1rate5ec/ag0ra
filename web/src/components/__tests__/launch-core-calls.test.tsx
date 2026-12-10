/** Launch core screens never call a switched-off module (third-pass N3, Kimi V1 Phase 2 item 10). The server answers
 * 404 for every route of an `off` module, so a core screen that calls one logs a failed request and, worse, may show
 * a broken panel. Each core screen is rendered with the launch feature set (mock /v1/features) and every API path it
 * requests is checked against the launch manifest. */
import { readFileSync } from "node:fs";
import path from "node:path";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { ApiError, setMockMode } from "@/lib/api/http";
import { mockHandle, resetMock } from "@/lib/api/mock/router";
import { resetFeatures } from "@/lib/api/mock/features";
import { setSession, devSession } from "@/lib/auth/session";
import { AuthProvider } from "@/lib/auth/AuthProvider";

const calls: string[] = [];
/** The network: every request is recorded, then answered by the mock router (mock mode is off so requests really go
 * through fetch, as in production). */
async function fakeFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = new URL(String(input));
  const p = url.pathname.replace(/^\/v1/, "");
  calls.push(p);
  const query = Object.fromEntries(url.searchParams.entries());
  try {
    const out = await mockHandle(init?.method ?? "GET", p, init?.body ? JSON.parse(String(init.body)) : undefined, query);
    return new Response(out === undefined ? null : JSON.stringify(out), { status: out === undefined ? 204 : 200 });
  } catch (e) {
    const status = e instanceof ApiError ? e.status : 500;
    return new Response(JSON.stringify({ detail: e instanceof Error ? e.message : "error" }), { status });
  }
}
let params: Record<string, string> = {};
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/home",
  useSearchParams: () => new URLSearchParams("q=soil"), useParams: () => params,
}));

const manifest = JSON.parse(readFileSync(path.resolve(import.meta.dirname, "../../../../services/agora/release_manifest.json"), "utf8")) as {
  modules: Record<string, { channel: string }>;
};
const OFF = new Set(Object.entries(manifest.modules).filter(([, m]) => m.channel === "off").map(([n]) => n));

/** The module a request path belongs to: routers are mounted at /v1/<module> (feed social routes sit under /feed). */
const moduleOf = (p: string) => p.split("?")[0]!.split("/")[1] ?? "";

beforeEach(() => { setMockMode(false); vi.stubGlobal("fetch", fakeFetch); resetMock(); resetFeatures(); calls.length = 0; params = {}; setSession(devSession("u_ada")); });

const SCREENS: [string, () => Promise<{ default: React.ComponentType }>, Record<string, string>?][] = [
  ["home", () => import("@/app/(app)/home/page")],
  ["discover", () => import("@/app/(app)/discover/page")],
  ["requests", () => import("@/app/(app)/requests/page")],
  ["chats", () => import("@/app/(app)/chats/page")],
  ["group page", () => import("@/app/(app)/chats/[groupId]/page"), { groupId: "g_bayes" }],
  ["own profile", () => import("@/app/(app)/profile/page")],
  ["member profile", () => import("@/app/(app)/profile/[userId]/page"), { userId: "u_sofia" }],
  ["search", () => import("@/app/(app)/search/page")],
  ["notifications", () => import("@/app/(app)/notifications/page")],
  ["settings", () => import("@/app/(app)/settings/page")],
  ["groups directory", () => import("@/app/(app)/groups/explore/page")],
  ["onboarding", () => import("@/app/onboarding/page")],
  ["app shell", async () => {
    const { AppShell } = await import("@/components/AppShell");
    return { default: () => <AppShell><h1>Screen</h1></AppShell> };
  }],
];

describe("launch core screens call only launch modules", () => {
  it("the manifest has off modules to check against", () => {
    expect(OFF.has("agents") && OFF.has("bots") && OFF.has("rosetta") && OFF.has("assists")).toBe(true);
  });

  for (const [name, load, p] of SCREENS) {
    it(name, async () => {
      params = p ?? {};
      const { default: Page } = await load();
      render(<AuthProvider><Page /></AuthProvider>);
      await screen.findAllByRole("heading", { level: 1 });
      // let every request of the first render (and the sections it mounts) go out
      await waitFor(() => expect(calls.length).toBeGreaterThan(0));
      await new Promise((r) => setTimeout(r, 300));
      const off = calls.filter((c) => OFF.has(moduleOf(c)));
      expect(off, `${name} called switched-off modules`).toEqual([]);
    });
  }
});
