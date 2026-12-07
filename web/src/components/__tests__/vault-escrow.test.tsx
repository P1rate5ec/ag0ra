import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { DealCard } from "../escrow/DealCard";
import { escrow } from "@/lib/api/escrow";
import VaultPage from "@/app/(app)/vault/page";
import * as crypto from "@/lib/vault/crypto";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/vault", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { setMockMode(true); resetMock(); });

describe("Vault screen", () => {
  it("generates a key, encrypts an entry and shows it watermarked", async () => {
    const real = crypto.exportIdentity;
    vi.spyOn(crypto, "exportIdentity").mockImplementation((id, p) => real(id, p, 1000));
    const user = userEvent.setup();
    render(<AuthProvider><VaultPage /></AuthProvider>);
    expect(screen.getByText(/not a patent/)).toBeInTheDocument();
    await user.type(await screen.findByLabelText(/Passphrase \(8\+/), "long passphrase");
    await user.type(screen.getByLabelText("Repeat passphrase"), "long passphrase");
    await user.click(screen.getByRole("button", { name: "Generate key" }));
    expect(await screen.findByText(/vault key is unlocked/, {}, { timeout: 15_000 })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Title (encrypted)"), "Fungi idea");
    await user.type(screen.getByLabelText("Content"), "nitrogen routing");
    await user.click(screen.getByRole("button", { name: "Encrypt and seal" }));
    expect(await screen.findByText("Fungi idea")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "View" }));
    expect(await screen.findByText(/nitrogen routing/)).toBeInTheDocument();
    expect(screen.getByTestId("watermark")).toHaveTextContent("View-only");
  }, 30_000);
});

describe("Deal Card", () => {
  it("shows every term and lets the buyer sign", async () => {
    const deal = await escrow.get("deal_1");
    const onChange = vi.fn();
    render(<DealCard deal={deal} onChange={onChange} />);
    const card = screen.getByRole("article", { name: "Deal Card" });
    for (const k of ["Parties", "Deliverable", "Check", "Price", "Licence", "Arbiter"]) expect(within(card).getByText(k)).toBeInTheDocument();
    expect(within(card).getByText(/not legal/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Sign the Deal Card" }));
    await vi.waitFor(() => expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ state: "accepted" })));
  });
});
