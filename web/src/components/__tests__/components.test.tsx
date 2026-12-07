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

describe("Onboarding", () => {
  it("walks the steps and saves each one", async () => {
    const onDone = vi.fn();
    const user = userEvent.setup();
    render(<Onboarding onDone={onDone} />);
    expect(screen.getByRole("heading", { name: "About you" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Display name")).toHaveValue("Ada Okafor"));  // prefilled (review #8)
    await user.clear(screen.getByLabelText("Display name"));
    await user.type(screen.getByLabelText("Display name"), "Ada O.");
    await user.type(screen.getByLabelText("Short bio"), "Ecologist");
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("heading", { name: "Your fields" })).toBeInTheDocument();
    expect(mockDb().profiles.u_ada!.display_name).toBe("Ada O.");
    await user.type(screen.getByLabelText("Fields"), "Neuroscience{enter}");
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("heading", { name: "Methods and skills" })).toBeInTheDocument();
    expect(mockDb().profiles.u_ada!.fields).toEqual(["Neuroscience"]);
    for (let i = 0; i < 7; i++) await user.click(await screen.findByRole("button", { name: "Skip" }));
    expect(await screen.findByRole("heading", { name: "Import your papers" })).toBeInTheDocument();
    await user.click(screen.getByLabelText("Import my works from ORCID"));
    expect(screen.getByLabelText(/Your ORCID iD/)).toBeInTheDocument();  // review #13: the iD can be given here
    await user.click(screen.getByRole("button", { name: "Finish" }));
    await vi.waitFor(() => expect(onDone).toHaveBeenCalled());
  });
});
