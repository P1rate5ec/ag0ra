import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import BusinessPage from "@/app/(app)/business/page";
import { OrgDetail } from "../business/OrgDetail";
import { business, priceLabel } from "@/lib/api/business";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace: vi.fn() }), usePathname: () => "/business", useSearchParams: () => new URLSearchParams(), useParams: () => ({}) }));
beforeEach(() => { setMockMode(true); resetMock(); push.mockReset(); });

describe("Business hub", () => {
  it("shows the member promise, directory, briefs and proposed plans", async () => {
    render(<BusinessPage />);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("on their terms");
    expect(await screen.findByText("Searching or browsing members")).toBeInTheDocument();
    const card = await screen.findByRole("link", { name: /Fungal networks/ });
    expect(card).toHaveAttribute("href", "/business/mycelia-labs");
    expect(await screen.findByRole("article", { name: "Try our soil sensor kit for 3 weeks" })).toBeInTheDocument();
    const plan = await screen.findByRole("article", { name: "Business plan" });
    expect(within(plan).getByText("CAD 349/mo")).toBeInTheDocument();
  });

  it("lets a member raise a hand and change intro consent", async () => {
    const user = userEvent.setup();
    render(<BusinessPage />);
    const brief = await screen.findByRole("article", { name: "Try our soil sensor kit for 3 weeks" });
    await user.click(within(brief).getByRole("button", { name: "Interested" }));
    await user.type(within(brief).getByLabelText(/Note to them/), "I run a bog lab");
    await user.click(within(brief).getByRole("button", { name: "Raise my hand" }));
    expect(await within(brief).findByText(/pen name and this note/)).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Stop all business intros" }));
    expect(await screen.findByText("All business intros stopped.")).toBeInTheDocument();
    expect((await business.me()).optin).toEqual({ categories: [], paused: true });
  });

  it("creates a startup page and goes to it", async () => {
    const user = userEvent.setup();
    render(<BusinessPage />);
    await user.type(await screen.findByLabelText("Name"), "Tidepool AI");
    await user.click(screen.getByRole("button", { name: "Create page" }));
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/business/tidepool-ai"));
  });
});

describe("Organisation page", () => {
  it("shows owner tools with pen names only on raised hands", async () => {
    render(<OrgDetail slug="mycelia-labs" />);
    expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("Mycelia Labs");
    const hand = await screen.findByRole("article", { name: "Raised hand from quiet-heron" });
    expect(within(hand).getByText(/ORCID-verified/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Interested" })).toBeNull();
  });

  it("formats prices", () => {
    expect(priceLabel({ price_minor: 0, currency: "CAD" } as never)).toBe("Free");
    expect(priceLabel({ price_minor: null, currency: "CAD" } as never)).toBe("Custom");
  });
});
