/** account.me() before the one-time age check does not ask for the profile (the API refuses it with a 403). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import { account } from "@/lib/api/account";
import { setSession, devSession } from "@/lib/auth/session";

beforeEach(() => { setMockMode(false); resetMock(); setSession(devSession("u_ada")); });
afterEach(() => { vi.unstubAllGlobals(); setMockMode(null); });

function api(ageChecked: boolean) {
  const paths: string[] = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
    const p = new URL(String(input)).pathname;
    paths.push(p);
    const body = p.endsWith("/account/me") ? { ...mockDb().me, age_checked: ageChecked, adult_confirmed: ageChecked }
      : ageChecked ? { onboarding: { completed: true } } : { detail: "Do the age check first." };
    return new Response(JSON.stringify(body), { status: p.endsWith("/profile/me") && !ageChecked ? 403 : 200 });
  });
  return paths;
}

describe("account.me", () => {
  it("before the age check: no profile request, not onboarded", async () => {
    const paths = api(false);
    const me = await account.me();
    expect(me.age_confirmed).toBe(false);
    expect(me.onboarded).toBe(false);
    expect(paths).toEqual(["/v1/account/me"]);
  });

  it("after the age check: reads onboarding from the profile", async () => {
    const paths = api(true);
    const me = await account.me();
    expect(me.onboarded).toBe(true);
    expect(paths).toEqual(["/v1/account/me", "/v1/profile/me"]);
  });
});
