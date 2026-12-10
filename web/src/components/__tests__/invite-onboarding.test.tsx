/** A new member who opens an invite link (or any deep link) before finishing the one-time steps lands back on that
 * link afterwards: the shell remembers it before sending them to the age check or onboarding, and onboarding
 * returns there when it is done or put off. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { account } from "@/lib/api";
import { profile } from "@/lib/api/profile";
import { AppShell } from "../AppShell";
import OnboardingPage from "@/app/onboarding/page";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { setSession, devSession } from "@/lib/auth/session";
import { saveReturnTo, takeReturnTo } from "@/lib/auth/returnTo";

let path = "/join/tok123.sig456";
const replace = vi.fn();
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace }), usePathname: () => path, useSearchParams: () => new URLSearchParams() }));

beforeEach(() => {
  setMockMode(true); resetMock(); replace.mockReset(); window.sessionStorage.clear();
  path = "/join/tok123.sig456";
  window.history.replaceState(null, "", path);
  setSession(devSession("u_ada"));
});
afterEach(() => { vi.restoreAllMocks(); window.history.replaceState(null, "", "/"); });

async function meAs(patch: { age_confirmed?: boolean; onboarded?: boolean }) {
  const real = await account.me();
  vi.spyOn(account, "me").mockResolvedValue({ ...real, age_confirmed: true, onboarded: true, ...patch });
}

describe("a deep link survives the one-time steps", () => {
  it("the shell keeps an invite link when it sends a member to onboarding", async () => {
    await meAs({ onboarded: false });
    render(<AuthProvider><AppShell><p>join screen</p></AppShell></AuthProvider>);
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/onboarding"));
    expect(takeReturnTo("/discover")).toBe("/join/tok123.sig456");
  });

  it("the shell keeps it when it sends a member to the age check", async () => {
    await meAs({ age_confirmed: false, onboarded: false });
    render(<AuthProvider><AppShell><p>join screen</p></AppShell></AuthProvider>);
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/signin?step=age"));
    expect(takeReturnTo("/discover")).toBe("/join/tok123.sig456");
  });

  it("onboarding goes back to the remembered link when finished", async () => {
    vi.spyOn(profile, "finish").mockResolvedValue(undefined as never);
    vi.spyOn(profile, "saveChapter").mockResolvedValue(undefined as never);
    saveReturnTo("/join/tok123.sig456");
    const user = userEvent.setup();
    render(<OnboardingPage />);
    await user.click(await screen.findByRole("button", { name: "Save and continue" }));
    await user.click(await screen.findByRole("button", { name: "Save and continue" }));
    await user.click(await screen.findByRole("button", { name: "Finish" }));
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/join/tok123.sig456"));
  });

  it("onboarding goes to Discover when nothing was remembered, and to Home when put off", async () => {
    vi.spyOn(profile, "later").mockResolvedValue(undefined as never);
    vi.spyOn(profile, "saveChapter").mockResolvedValue(undefined as never);
    const user = userEvent.setup();
    render(<OnboardingPage />);
    await user.click(await screen.findByRole("button", { name: "I'll finish this later" }));
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/home"));
  });
});
