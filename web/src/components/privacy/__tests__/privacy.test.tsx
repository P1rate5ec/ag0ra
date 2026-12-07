import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import { privacy } from "@/lib/api/privacy";
import { PrivacyCheckup } from "../PrivacyCheckup";
import { DataControlsSection } from "../DataControls";

const signOut = vi.fn();
vi.mock("@/lib/auth/AuthProvider", () => ({ useAuth: () => ({ signOut }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/settings", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { setMockMode(true); resetMock(); signOut.mockReset(); });

describe("PrivacyCheckup", () => {
  it("walks five steps with links and saves toggles", async () => {
    render(<PrivacyCheckup />);
    expect(await screen.findByText("Step 1 of 5: Your profile")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Review who sees each field" })).toHaveAttribute("href", "#privacy");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    const email = screen.getByLabelText("Let people who know my e-mail address find me");
    expect(email).not.toBeChecked();
    expect(screen.getByLabelText("Let search engines show my public profile")).not.toBeChecked();
    await userEvent.click(email);
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect((await privacy.get()).discoverable_by_email).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    const receipts = screen.getByLabelText("Send read receipts");
    expect(receipts).toBeChecked();
    await userEvent.click(receipts);
    expect((await privacy.get()).read_receipts).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("link", { name: "Review AI settings" })).toHaveAttribute("href", "#ai");
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("link", { name: "Review security" })).toHaveAttribute("href", "#security");
    await userEvent.click(screen.getByRole("button", { name: "Finish" }));
    expect(screen.getByText(/Checkup done/)).toBeInTheDocument();
  });
});

describe("DataControlsSection", () => {
  it("is the data card and downloads the export", async () => {
    const create = vi.fn(() => "blob:x");
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() }));
    const { container } = render(<DataControlsSection />);
    expect(container.querySelector("section#data.card")).not.toBeNull();
    await userEvent.click(await screen.findByRole("button", { name: "Download my data" }));
    expect(await screen.findByText(/Your data is downloaded/)).toBeInTheDocument();
    expect(create).toHaveBeenCalled();
  });

  it("schedules deletion with a grace period, then the banner cancels it", async () => {
    render(<DataControlsSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Delete my account in 30 days" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete in 30 days" }));
    expect(await screen.findByText(/will be deleted on/)).toBeInTheDocument();
    expect(signOut).toHaveBeenCalled();
    expect(mockDb().me.status).toBe("deactivated");
    await userEvent.click(screen.getByRole("button", { name: "Keep my account" }));
    expect(await screen.findByText("Deletion cancelled. Welcome back.")).toBeInTheDocument();
    expect(mockDb().me.status).toBe("active");
  });

  it("deactivates with an in-place confirm and deletes now only after typing DELETE", async () => {
    render(<DataControlsSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Deactivate my account" }));
    await userEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    expect(mockDb().me.status).toBe("deactivated");
    expect(signOut).toHaveBeenCalledTimes(1);
    const now = screen.getByRole("button", { name: "Delete my account now" });
    expect(now).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/type DELETE to confirm/), "DELETE");
    await userEvent.click(now);
    expect(mockDb().me.status).toBe("deleted");
  });
});
