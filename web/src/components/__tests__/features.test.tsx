import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { FeatureScreen } from "../FeatureScreen";
import { featureBySlug } from "@/lib/features";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import AllTools from "@/app/(app)/tools/page";
import { setMockFeatures } from "@/lib/api/mock/features";

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => setMockMode(null));

describe("FeatureScreen", () => {
  it("shows notices, preview tag, items and runs an action", async () => {
    render(<FeatureScreen feature={featureBySlug("missing-piece")!} />);
    expect(screen.getByText("Preview: not connected")).toBeInTheDocument();
    expect(await screen.findByText(/mixed-effects model/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "I can help" }));
  });
  it("creates an item from the form", async () => {
    render(<FeatureScreen feature={featureBySlug("missing-piece")!} />);
    await userEvent.click(await screen.findByRole("button", { name: "Post a missing piece" }));
    await userEvent.type(screen.getByLabelText(/What is blocking you/), "Need a crystallographer");
    const form = screen.getByRole("form", { name: "Post a missing piece" });
    await userEvent.click(form.querySelector("button[type=submit]")!);
    expect(await screen.findByText("Need a crystallographer")).toBeInTheDocument();
  });
  it("asks for a group on group-scoped features and shows legal notices", async () => {
    render(<FeatureScreen feature={featureBySlug("payments")!} />);
    expect(screen.getByText(/Sandbox payments/)).toBeInTheDocument();
    expect((await screen.findAllByText("Choose a group first.")).length).toBeGreaterThan(0);
  });
});

describe("All tools", () => {
  it("filters by search", async () => {
    setMockFeatures({ vault: "labs", seal: "labs", payments: "beta" });
    render(<AllTools />);
    expect(await screen.findByText("Idea Vault")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Search tools"), "wallet");
    expect(screen.queryByText("Idea Vault")).not.toBeInTheDocument();
    expect(screen.getByText("Wallet and split plans")).toBeInTheDocument();
    expect(screen.getByText("Beta")).toBeInTheDocument(); // release-state label
  });

  it("lists only released tools: none of the switched-off ones at launch (Kimi Phase 2 item 10)", async () => {
    render(<AllTools />);
    expect(await screen.findByText("Governance")).toBeInTheDocument(); // core (non-money governance)
    expect(screen.queryByText("Idea Vault")).toBeNull();
    expect(screen.queryByText("Wallet and split plans")).toBeNull();
    expect(screen.queryByText("Escrow deals")).toBeNull();
  });
});

describe("Over My Shoulder", () => {
  it("joins the video room in a new tab", async () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    render(<FeatureScreen feature={featureBySlug("over-my-shoulder")!} />);
    expect(await screen.findByText("Confocal microscope")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Join video" }));
    await vi.waitFor(() => expect(open).toHaveBeenCalledWith("https://meet.jit.si/agora-mock-session", "_blank", "noopener,noreferrer"));
  });
});

describe("group-scoped lists", () => {
  it("loads the lists after a group is picked (no crash on the placeholder)", async () => {
    render(<FeatureScreen feature={featureBySlug("near-miss")!} />);
    const picker = await screen.findByLabelText("Group");
    await vi.waitFor(() => expect(picker.querySelectorAll("option").length).toBeGreaterThan(1));
    await userEvent.selectOptions(picker, (picker.querySelectorAll("option")[1] as HTMLOptionElement).value);
    expect((await screen.findAllByText("Nothing here yet.")).length).toBe(2);
  });
  it("probes flagged features with a list that needs no group", async () => {
    const { FEATURES, probePath } = await import("@/lib/features");
    for (const f of FEATURES.filter((x) => x.flagged && x.sections.some((s) => s.list))) expect(probePath(f) ?? "", f.slug).not.toContain("{");
  });
});
