import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { rankFor, THRESHOLDS } from "@/lib/api/mock/reputation";
import { reputation, sourceLabel } from "@/lib/api/reputation";
import { notificationLink } from "@/lib/api/notifications";
import { MAIN_NAV } from "@/lib/nav";
import { ROUTE_GLYPHS } from "@/lib/glyphs";
import { RankBadge, ReputationSettingsSection } from "../Reputation";
import ReputationPage from "@/app/(app)/reputation/page";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/reputation", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { setMockMode(true); resetMock(); });

describe("reputation names and ladder", () => {
  it("uses the locked names and 25 steps", async () => {
    const lad = await reputation.ladder();
    expect(lad.tiers).toEqual(["Scholar", "Encyclopedist", "Psychohistorian", "First Speaker", "Bombadil"]);
    expect(lad.levels).toEqual(["Rama", "Delta-V", "Baxter", "Axiom", "Parallax"]);
    expect(lad.steps).toHaveLength(25);
    expect(lad.awards.map((a) => a.name)).toEqual(expect.arrayContaining(["The Prime Radiant", "The Vault", "Seldon Crisis", "The Whisper-Ship"]));
    expect(THRESHOLDS).toHaveLength(25);
    expect(rankFor(0).name).toBe("Scholar · Rama");
    expect(rankFor(22415).name).toBe("Bombadil · Parallax");
    expect(rankFor(2400).parsecs).toBe(2);
  });

  it("is in the nav with a glyph and notifications link to it", () => {
    expect(MAIN_NAV.some((n) => n.href === "/reputation")).toBe(true);
    expect(ROUTE_GLYPHS["/reputation"]).toBe("star");
    expect(notificationLink({ id: "n", kind: "reputation.rank_up", source: "agora", title: "", body: "", data: {}, read: false, created_at: "" })).toBe("/reputation");
    expect(sourceLabel("assists.accepted")).toMatch(/accepted/);
  });
});

describe("RankBadge", () => {
  it("shows a public rank and nothing for a hidden one", async () => {
    const { unmount } = render(<RankBadge userId="u_lin" />);
    expect(await screen.findByText("Encyclopedist · Rama")).toBeInTheDocument();
    unmount();
    const { container } = render(<RankBadge userId="u_sofia" />);
    await new Promise((r) => setTimeout(r, 20));
    expect(container).toBeEmptyDOMElement();
  });
});

describe("Your reputation page", () => {
  it("shows tier progress, recent Radiants and awards, and hides an award", async () => {
    const user = userEvent.setup();
    render(<ReputationPage />);
    expect(await screen.findByRole("heading", { name: /Scholar · Axiom/ })).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: /Scholar · Parallax/ })).toBeInTheDocument();
    expect(screen.getByText("An assist you gave was accepted")).toBeInTheDocument();
    expect(screen.getByText("Rescued the cohort analysis.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Hide from profile/ }));
    expect(await screen.findByRole("button", { name: /Show on profile/ })).toBeInTheDocument();
  });

  it("settings toggle defaults to just me and saves", async () => {
    const user = userEvent.setup();
    render(<ReputationSettingsSection />);
    const select = await screen.findByLabelText("Who sees your rank");
    await vi.waitFor(() => expect(select).not.toBeDisabled());
    expect(select).toHaveValue("private");
    await user.selectOptions(select, "public");
    expect(await screen.findByText("Rank visibility saved.")).toBeInTheDocument();
    expect((await reputation.settings()).rank_visibility).toBe("public");
  });
});
