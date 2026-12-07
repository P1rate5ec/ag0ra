import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { setMockActions } from "@/lib/api/mock/safety";
import { safety } from "@/lib/api/safety";
import { SafetySection } from "../SafetySection";
import { AccountStatus } from "../AccountStatus";
import { BlockReport } from "@/components/BlockReport";
import AccountStatusPage from "@/app/(app)/account-status/page";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));

beforeEach(() => { setMockMode(true); resetMock(); });

describe("BlockReport mute and restrict", () => {
  it("offers mute and restrict next to block and report", async () => {
    const user = userEvent.setup();
    render(<BlockReport targetId="u_lin" userId="u_lin" name="Lin" />);
    for (const n of ["Block", "Mute", "Restrict", "Report"]) expect(screen.getByRole("button", { name: n })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Mute" }));
    expect(await screen.findByText(/Lin is muted/)).toBeInTheDocument();
    expect((await safety.mutes()).map((p) => p.user_id)).toEqual(["u_lin"]);
    await user.click(screen.getByRole("button", { name: "Restrict" }));
    expect(await screen.findByText(/Lin is restricted/)).toBeInTheDocument();
    expect((await safety.restricts()).map((p) => p.display_name)).toEqual(["Lin Haoran"]);
    await user.click(screen.getByRole("button", { name: "Unmute" }));
    expect(await safety.mutes()).toEqual([]);
  });
});

describe("SafetySection", () => {
  it("lists muted people and unmutes, edits muted words with expiry, and saves contact prefs", async () => {
    await safety.mute("u_lin");
    const user = userEvent.setup();
    const { container } = render(<SafetySection />);
    expect(container.querySelector("#safety")).not.toBeNull();
    await user.click(await screen.findByRole("button", { name: "Unmute Lin Haoran" }));
    expect(await screen.findByText("Unmute done for Lin Haoran.")).toBeInTheDocument();
    expect(await screen.findByText("spoilers")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Word or phrase"), "Hot Take");
    await user.selectOptions(screen.getByLabelText("For how long"), "7d");
    await user.click(screen.getByRole("button", { name: "Mute word" }));
    expect(await screen.findByText(/Posts with "hot take" are hidden/)).toBeInTheDocument();
    expect((await safety.mutedWords()).find((w) => w.phrase === "hot take")?.expires_at).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Unmute word spoilers" }));
    await waitFor(() => expect(screen.queryByText("spoilers")).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("radio", { name: "Everyone" })).toBeChecked());
    await user.click(screen.getByRole("radio", { name: "People I share a group with" }));
    await waitFor(async () => expect((await safety.contactPrefs()).allow).toBe("groups"));
    await user.selectOptions(screen.getByLabelText("Requests from anyone else"), "refuse");
    await waitFor(async () => expect((await safety.contactPrefs()).outside).toBe("refuse"));
  });

  it("shows filtered requests on demand and never states an age", async () => {
    const user = userEvent.setup();
    const { container } = render(<SafetySection />);
    await user.click(await screen.findByRole("button", { name: /Filtered requests \(1\)/ }));
    expect(screen.getByText("Quick question about your preprint")).toBeInTheDocument();
    expect(container.textContent ?? "").not.toMatch(/\bage\b|\b(13|18) or older|adult|minor|teen|zulip|mastodon|keycloak|jitsi/i);
  });
});

describe("Account status", () => {
  it("says good standing when there are no actions and lists my reports", async () => {
    render(<AccountStatusPage />);
    expect(await screen.findByText(/in good standing/)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Reports you made" })).toBeInTheDocument();
    expect(await screen.findByText(/The content was removed/)).toBeInTheDocument();
    expect(screen.getByText("Being reviewed")).toBeInTheDocument();
  });

  it("lists actions with reason, affected content and appeals once", async () => {
    setMockActions([{ id: "a1", kind: "remove_content", reason: "", active: true, created_at: new Date().toISOString(),
      reason_category: "harassment", content: { kind: "feed_status", target_id: "s1" }, appeal: null }]);
    const user = userEvent.setup();
    render(<AccountStatus />);
    const item = await screen.findByRole("listitem", { name: "Content removed" });
    expect(within(item).getByText("Reason: Harassment")).toBeInTheDocument();
    expect(within(item).getByText("Affected: A post in the feed")).toBeInTheDocument();
    await user.click(within(item).getByRole("button", { name: "Appeal" }));
    await user.type(within(item).getByLabelText(/reconsidered/), "It was a quote");
    await user.click(within(item).getByRole("button", { name: "Send appeal" }));
    expect(await within(item).findByText("Appeal under review")).toBeInTheDocument();
    expect(within(item).queryByRole("button", { name: "Appeal" })).toBeNull();
  });
});
