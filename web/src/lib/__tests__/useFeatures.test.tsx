// Review R3: a session expiry must not switch modules off (module pages would unmount under the sign-in prompt).
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { useFeatures } from "@/lib/useFeatures";
import { markSessionExpired, resetSessionStoreForTests, setSession } from "@/lib/auth/session";
import { setMockMode } from "@/lib/api/http";
import { isEnabled, moduleForPath } from "@/lib/release";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

afterEach(() => {
  setMockMode(null);
  vi.unstubAllGlobals();
});

it("keeps the member's features after the session expires (no refetch, no 401 switching modules off)", async () => {
  resetSessionStoreForTests();
  setMockMode(false);
  const fetchMock = vi.fn(async () => json(200, { modules: { vault: "ga" }, staff: false }));
  vi.stubGlobal("fetch", fetchMock);
  setSession({ accessToken: "dev:u_ada", kind: "dev", userId: "u_ada" });
  const { result } = renderHook(() => useFeatures());
  await waitFor(() => expect(result.current.data).toBeDefined());
  const mod = moduleForPath("/vault");
  expect(isEnabled(result.current.data, mod)).toBe(true);
  fetchMock.mockImplementation(async () => json(401, { detail: "Not authenticated" }));
  act(() => markSessionExpired());
  await new Promise((r) => setTimeout(r, 30));
  expect(isEnabled(result.current.data, mod)).toBe(true);
  expect(result.current.loading).toBe(false);
  expect(fetchMock).toHaveBeenCalledTimes(1);
  // A 401 on a reload while expired still keeps the last set.
  act(() => result.current.reload());
  await waitFor(() => expect(result.current.fetching).toBe(false));
  expect(isEnabled(result.current.data, mod)).toBe(true);
  expect(result.current.error).toBeNull();
});

it("another member signing in gets their own features, never the previous member's", async () => {
  resetSessionStoreForTests();
  setMockMode(false);
  const fetchMock = vi.fn(async () => json(200, { modules: { vault: "ga" }, staff: false }));
  vi.stubGlobal("fetch", fetchMock);
  setSession({ accessToken: "dev:u_ada", kind: "dev", userId: "u_ada" });
  const { result } = renderHook(() => useFeatures());
  await waitFor(() => expect(result.current.data).toBeDefined());
  fetchMock.mockImplementation(async () => json(200, { modules: {}, staff: false }));
  act(() => setSession({ accessToken: "dev:u_bob", kind: "dev", userId: "u_bob" }));
  await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(result.current.loading).toBe(false));
  expect(isEnabled(result.current.data, moduleForPath("/vault"))).toBe(false);
});
