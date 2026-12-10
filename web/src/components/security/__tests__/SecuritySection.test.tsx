import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { security } from "@/lib/api/security";
import { setupDestination, SecuritySection } from "../SecuritySection";
import { devSession, getSession, setSession } from "@/lib/auth/session";

const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace }), usePathname: () => "/settings", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { setMockMode(true); resetMock(); });

describe("security api (mock)", () => {
  it("returns overview, sessions and setup links with kc_action names", async () => {
    const o = await security.overview();
    expect(o.two_factor).toBe(true);
    expect(o.recovery_codes_left).toBe(3);
    expect(o.checkup.find((i) => i.key === "passkey")?.done).toBe(false);
    expect((await security.sessions()).some((s) => s.current)).toBe(true);
    expect((await security.setup("recovery-codes")).action).toBe("CONFIGURE_RECOVERY_AUTHN_CODES");
    expect((await security.setup("passkey")).action).toBe("webauthn-register-passwordless");
    expect(JSON.stringify(await security.sessions())).not.toMatch(/ip/i);
  });

  it("keeps mock setup local", async () => {
    expect(await setupDestination("totp")).toEqual({ url: "/settings?security=updated#security", local: true });
  });
});

describe("SecuritySection", () => {
  it("shows status rows, explains recovery codes and the checkup", async () => {
    const { container } = render(<SecuritySection />);
    expect(container.querySelector("section#security.card")).not.toBeNull();
    const methods = await screen.findByRole("list", { name: "Sign-in methods" });
    expect(within(methods).getByText("Authenticator app")).toBeInTheDocument();
    expect(within(methods).getByText(/Only 3 left/)).toBeInTheDocument();
    expect(within(methods).getByRole("button", { name: "Regenerate" })).toBeEnabled();
    expect(screen.getByText(/about 10 one-time codes/)).toBeInTheDocument();
    expect(screen.getByText(/Each code works once/)).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Security checkup" })).toHaveTextContent("Add a passkey");
    expect(document.body.textContent).not.toMatch(/Keycloak|Zulip|Mastodon|Jitsi/);
  });

  it("regenerates recovery codes in mock mode", async () => {
    render(<SecuritySection />);
    await userEvent.click(await screen.findByRole("button", { name: "Regenerate" }));
    await waitFor(() => expect(screen.getByText("10 codes left")).toBeInTheDocument());
  });

  it("signs out one device, then everywhere after confirming", async () => {
    render(<SecuritySection />);
    const list = await screen.findByRole("list", { name: "Signed-in devices" });
    expect(within(list).getByText("This device")).toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: /Sign out Agora on the web · Chat/ })).toBeNull();
    await userEvent.click(within(list).getByRole("button", { name: "Sign out Agora app" }));
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Signed out of Agora app."));
    expect(await security.sessions()).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Sign out everywhere" }));
    const ask = screen.getByRole("group", { name: /every device/ });
    await userEvent.click(within(ask).getByRole("button", { name: "Sign out everywhere" }));
    expect(await security.sessions()).toHaveLength(0);
  });

  it("sign out everywhere also ends the session on this device and goes to sign-in", async () => {
    setSession(devSession("u_ada"));
    replace.mockReset();
    render(<SecuritySection />);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out everywhere" }));
    const ask = screen.getByRole("group", { name: /every device/ });
    await userEvent.click(within(ask).getByRole("button", { name: "Sign out everywhere" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/signin"));
    expect(getSession()).toBeNull();
  });
});
