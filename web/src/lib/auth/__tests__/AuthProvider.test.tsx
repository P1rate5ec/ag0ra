import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { AuthProvider, useAuth } from "../AuthProvider";
import { markSessionExpired, resetSessionStoreForTests, setSession } from "../session";
import { setTokenFetch } from "../tokens";

function Probe() {
  const { session, ready, expired } = useAuth();
  return <p data-testid="probe">{ready ? `${session?.userId ?? "none"}|${session?.accessToken ?? ""}|${expired}` : "loading"}</p>;
}

beforeEach(() => resetSessionStoreForTests());
afterEach(() => setTokenFetch(null));

describe("AuthProvider (audit H7)", () => {
  it("follows the session store instead of reading it once on mount", async () => {
    setTokenFetch(vi.fn());
    setSession({ accessToken: "at-1", kind: "oidc", userId: "kc-1", expiresAt: Date.now() + 300_000, refreshToken: "rt" });
    render(<AuthProvider><Probe /><textarea defaultValue="draft" aria-label="draft" /></AuthProvider>);
    expect(screen.getByTestId("probe").textContent).toBe("kc-1|at-1|false");
    act(() => setSession({ accessToken: "at-2", kind: "oidc", userId: "kc-1", expiresAt: Date.now() + 300_000, refreshToken: "rt2" }));
    expect(screen.getByTestId("probe").textContent).toBe("kc-1|at-2|false");

    act(() => markSessionExpired());
    // Still "signed in" as far as the page layout goes (no redirect wipes the form), tokens gone, prompt shown.
    expect(screen.getByTestId("probe").textContent).toBe("kc-1||true");
    expect(screen.getByRole("alertdialog")).toHaveTextContent("Your session has ended");
    expect(screen.getByRole("button", { name: "Sign in again" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Sign in$/ })).toBeNull();
    expect((screen.getByLabelText("draft") as HTMLTextAreaElement).value).toBe("draft");
  });
});

describe("AuthProvider sign in again (dev)", () => {
  it("clears the ended session so the shell goes to sign-in", async () => {
    setSession({ accessToken: "dev:u_1", kind: "dev", userId: "u_1" });
    render(<AuthProvider><Probe /></AuthProvider>);
    act(() => markSessionExpired());
    await act(async () => screen.getByRole("button", { name: "Sign in again" }).click());
    expect(screen.getByTestId("probe").textContent).toBe("none||false");
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });
});
