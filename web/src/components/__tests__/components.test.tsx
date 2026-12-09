import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SuggestionCard } from "../SuggestionCard";
import { BlockReport } from "../BlockReport";
import { Onboarding } from "../Onboarding";
import { ListInput } from "../ListInput";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import type { Suggestion } from "@/lib/api/matching";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));

const s: Suggestion = { user_id: "u_lin", display_name: "Lin Haoran", headline: "Mathematician", fields: ["Mathematics"], score: 0.9, why: "Shared diffusion math", cross_field: true };

beforeEach(() => { setMockMode(true); resetMock(); });

describe("SuggestionCard", () => {
  it("shows why-you-match and handles save/skip/connect with keyboard", async () => {
    const onSave = vi.fn(), onSkip = vi.fn(), onConnect = vi.fn();
    render(<SuggestionCard s={s} onSave={onSave} onSkip={onSkip} onConnect={onConnect} />);
    expect(screen.getByText("Shared diffusion math")).toBeInTheDocument();
    expect(screen.getByText("Cross-field")).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(onSave).toHaveBeenCalledWith(s);
    await user.click(screen.getByRole("button", { name: "Skip" }));
    expect(onSkip).toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Connect" }));
    await user.type(screen.getByLabelText("Short note"), "Hello{enter}");
    await user.click(screen.getByRole("button", { name: "Send request" }));
    expect(onConnect).toHaveBeenCalledWith(s, expect.stringContaining("Hello"));
  });
});

describe("BlockReport", () => {
  it("blocks after confirmation and files a report", async () => {
    const user = userEvent.setup();
    render(<BlockReport targetId="u_lin" userId="u_lin" name="Lin" />);
    await user.click(screen.getByRole("button", { name: "Block" }));
    await user.click(screen.getByRole("button", { name: "Block Lin" }));
    expect(await screen.findByText("Lin is blocked.")).toBeInTheDocument();
    expect(mockDb().blocks).toContain("u_lin");
    await user.click(screen.getByRole("button", { name: "Report" }));
    await user.selectOptions(screen.getByLabelText("Reason"), "harassment");
    await user.click(screen.getByRole("button", { name: "Send report" }));
    expect(await screen.findByText(/moderators will review/)).toBeInTheDocument();
  });
});

describe("ListInput", () => {
  it("adds deduplicated items and removes them", async () => {
    const user = userEvent.setup();
    let v: string[] = [];
    const { rerender } = render(<ListInput id="x" label="Fields" value={v} onChange={(n) => (v = n)} />);
    await user.type(screen.getByLabelText("Fields"), "Ecology, ecology, Math{enter}");
    expect(v).toEqual(["Ecology", "Math"]);
    rerender(<ListInput id="x" label="Fields" value={v} onChange={(n) => (v = n)} />);
    await user.click(screen.getByRole("button", { name: "Remove Math" }));
    expect(v).toEqual(["Ecology"]);
  });
});

describe("Onboarding (three parts, server-saved, Kimi V1 phase 2 #9)", () => {
  it("saves each part, previews what others see, imports verified works and finishes", async () => {
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<Onboarding onDone={onDone} />);
    expect(screen.getByRole("heading", { name: "About you" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Display name")).toHaveValue("Ada Okafor"));  // prefilled (review #8)
    await user.clear(screen.getByLabelText("Display name"));
    await user.type(screen.getByLabelText("Display name"), "Ada O.");
    await user.type(screen.getByLabelText("Fields"), "Neuroscience{enter}");
    await user.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByRole("heading", { name: "What you are looking for" })).toBeInTheDocument();
    expect(mockDb().profiles.u_ada!.display_name).toBe("Ada O.");
    expect(mockDb().profiles.u_ada!.fields).toContain("Neuroscience");
    expect(mockDb().onboarding.chapters.you).toBeTruthy();
    await user.click(screen.getByLabelText("mentor"));
    await user.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByRole("heading", { name: "Privacy and papers" })).toBeInTheDocument();
    expect(mockDb().profiles.u_ada!.goals).toContain("mentor");
    // Preview: bio is public, so any member sees it; making it private hides it everywhere (nothing saved yet).
    const member = await screen.findByRole("article", { name: "Any member" });
    await waitFor(() => expect(member).toHaveTextContent("Computational ecologist"));
    await user.selectOptions(screen.getByLabelText("Bio"), "private");
    await waitFor(() => expect(screen.getByRole("article", { name: "Any member" })).not.toHaveTextContent("Computational ecologist"));
    expect(screen.getByRole("article", { name: "A connection" })).not.toHaveTextContent("Computational ecologist");
    expect(mockDb().profiles.u_ada!.visibility.bio).toBe("public");
    // Verified import: Ada signed in with ORCID.
    await user.click(await screen.findByRole("button", { name: "Import verified works" }));
    expect(await screen.findByText("Works imported: 2.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Finish" }));
    await vi.waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(mockDb().profiles.u_ada!.visibility.bio).toBe("private");
    expect(mockDb().onboarding.finished).toBe(true);
  });

  it("resumes at the first part not saved after a reload", async () => {
    mockDb().onboarding.chapters = { you: { saved_at: "2026-12-07T00:00:00Z", skipped: false } };
    render(<Onboarding onDone={() => undefined} />);
    expect(await screen.findByRole("heading", { name: "What you are looking for" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Welcome back");
  });

  it("'I'll finish this later' saves the part and lets the member in", async () => {
    const onLater = vi.fn();
    const user = userEvent.setup();
    render(<Onboarding onDone={() => undefined} onLater={onLater} />);
    await waitFor(() => expect(screen.getByLabelText("Display name")).toHaveValue("Ada Okafor"));
    await user.type(screen.getByLabelText("Short bio"), " More.");
    await user.click(screen.getByRole("button", { name: "I'll finish this later" }));
    await vi.waitFor(() => expect(onLater).toHaveBeenCalled());
    expect(mockDb().onboarding.deferred).toBe(true);
    expect(mockDb().profiles.u_ada!.bio).toMatch(/More\.$/);
  });

  it("shows a save error and stays on the part", async () => {
    const { profile } = await import("@/lib/api/profile");
    vi.spyOn(profile, "saveChapter").mockRejectedValueOnce(new Error("Server down"));
    const user = userEvent.setup();
    render(<Onboarding onDone={() => undefined} />);
    await waitFor(() => expect(screen.getByLabelText("Display name")).toHaveValue("Ada Okafor"));
    await user.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Server down");
    expect(screen.getByRole("heading", { name: "About you" })).toBeInTheDocument();
  });
});
