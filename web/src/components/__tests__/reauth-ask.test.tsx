// Review R4: an export that needs a fresh sign-in asks before leaving the page. Review R9: registering this
// browser's key over a different registered key needs the acknowledgement tick.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode, ApiError } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { privacy } from "@/lib/api/privacy";
import { DataControlsSection } from "../privacy/DataControls";
import { REMOVE_KEY_QUESTION, VaultKeyPanel } from "../vault/VaultKeyPanel";

const reauth = vi.fn(async () => undefined);
const registerKey = vi.fn(async () => undefined);
vi.mock("@/lib/auth/AuthProvider", () => ({ useAuth: () => ({ signOut: vi.fn(), session: { userId: "u_ada" } }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/settings", useSearchParams: () => new URLSearchParams() }));
vi.mock("@/lib/vault/keyChange", async (orig) => ({
  ...(await orig<typeof import("@/lib/vault/keyChange")>()),
  startReauth: () => reauth(),
  registerKey: (...a: unknown[]) => registerKey(...(a as [])),
  myRegisteredKey: async () => ({ userId: "u_ada", key: { user_id: "u_ada", alg: "x25519", public_key: "OTHERKEY" } }),
}));
vi.mock("@/lib/vault/crypto", async (orig) => ({
  ...(await orig<typeof import("@/lib/vault/crypto")>()),
  loadWrappedIdentity: async () => storedW,
  forgetWrappedIdentity: (u: string) => forget(u),
}));
let storedW: unknown = null;
const forget = vi.fn(async (u: string) => void u);

beforeEach(() => { setMockMode(true); resetMock(); reauth.mockClear(); registerKey.mockClear(); forget.mockClear(); storedW = null; });

describe("export reauth (review R4)", () => {
  it("asks before sending the member to sign in again", async () => {
    vi.spyOn(privacy, "exportFile").mockRejectedValueOnce(new ApiError(401, "Sign in again", { code: "reauth_required" }));
    render(<DataControlsSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Download my data" }));
    expect(await screen.findByText(/please sign in again, then repeat this/)).toBeInTheDocument();
    expect(reauth).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Sign in again" }));
    expect(reauth).toHaveBeenCalledTimes(1);
  });

  it("'Not now' stays on the page", async () => {
    vi.spyOn(privacy, "exportFile").mockRejectedValueOnce(new ApiError(401, "Sign in again", { code: "reauth_required" }));
    render(<DataControlsSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Download my data" }));
    await userEvent.click(await screen.findByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("button", { name: "Sign in again" })).toBeNull();
    expect(reauth).not.toHaveBeenCalled();
  });
});

describe("register this browser's key (review R9)", () => {
  it("needs the replace tick before the account key is replaced", async () => {
    const identity = { privateKey: {} as CryptoKey, publicKeyB64: "THISBROWSERKEY" };
    render(<VaultKeyPanel identity={identity} onIdentity={vi.fn()} />);
    const btn = await screen.findByRole("button", { name: "Register this browser's key" });
    expect(btn).toBeDisabled();
    await userEvent.click(btn);
    expect(registerKey).not.toHaveBeenCalled();
    await userEvent.click(screen.getByLabelText(/Replace my registered vault key/));
    expect(btn).toBeEnabled();
    await userEvent.click(btn);
    expect(registerKey).toHaveBeenCalledWith("THISBROWSERKEY", expect.objectContaining({ public_key: "OTHERKEY" }));
  });
});

describe("vault key in this browser (review R2, same rule as the phone)", () => {
  it("is removed only after the member confirms the warning", async () => {
    storedW = { v: 1, public_key: "THISBROWSERKEY" };
    const onIdentity = vi.fn();
    render(<VaultKeyPanel identity={null} onIdentity={onIdentity} />);
    expect(await screen.findByText(/stays in this browser when you sign out/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Remove from this browser" }));
    expect(screen.getByText(REMOVE_KEY_QUESTION)).toBeInTheDocument();
    expect(forget).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Remove key" }));
    expect(forget).toHaveBeenCalledWith("u_ada");
    expect(await screen.findByRole("form", { name: "Create vault key" })).toBeInTheDocument();
  });
});
