import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { normalizeAuthorId, normalizeOrcid } from "@/lib/orcid";
import { integrations } from "@/lib/api/integrations";
import { ApiError } from "@/lib/api/http";
import { setLang } from "@/lib/i18n";
import { ProfileView } from "../ProfileView";
import { UnverifiedImportCard } from "../UnverifiedImport";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/profile",
  useSearchParams: () => new URLSearchParams(), useParams: () => ({}) }));
beforeEach(() => { setMockMode(true); resetMock(); vi.restoreAllMocks(); });

describe("ORCID iD validation", () => {
  it("checks format and the ISO 7064 check digit", () => {
    expect(normalizeOrcid("0000-0002-1825-0097")).toBe("0000-0002-1825-0097");
    expect(normalizeOrcid(" https://orcid.org/0000000218250097 ")).toBe("0000-0002-1825-0097");
    expect(normalizeOrcid("0000-0002-1694-233x")).toBe("0000-0002-1694-233X");
    expect(normalizeOrcid("0000-0002-1825-0098")).toBeNull();
    expect(normalizeOrcid("hello")).toBeNull();
    expect(normalizeAuthorId("https://openalex.org/A5000000001")).toBe("A5000000001");
    expect(normalizeAuthorId("W123")).toBeNull();
  });
});

describe("UnverifiedImportCard", () => {
  it("searches, picks a page, labels it unverified, and removes it", async () => {
    const user = userEvent.setup();
    render(<UnverifiedImportCard />);
    await user.type(await screen.findByLabelText("Your name"), "Ada");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Ada Okafor")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /This is me: import \(unverified\): Ada Okafor/ }));
    expect(await screen.findByText(/Imported \d+ works\. They are shown as unverified\./)).toBeInTheDocument();
    expect(screen.getByText("Linked identity (unverified)")).toBeInTheDocument();
    expect(screen.getByText("unverified")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove and delete imported works" }));
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByText(/The imported works were deleted/)).toBeInTheDocument();
    expect(screen.getByLabelText("Your name")).toBeInTheDocument();
  });

  it("shows an empty state, and an error with a working retry", async () => {
    const user = userEvent.setup();
    render(<UnverifiedImportCard />);
    const name = await screen.findByLabelText("Your name");
    await user.type(name, "zzz{enter}");
    expect(await screen.findByText(/No author pages found/)).toBeInTheDocument();
    await user.clear(name);
    await user.type(name, "fail{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("That did not work");
    const spy = vi.spyOn(integrations, "searchAuthors").mockResolvedValue({ results: [] });
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(spy).toHaveBeenCalledWith("fail"));
    expect(await screen.findByText(/No author pages found/)).toBeInTheDocument();
  });

  it("explains rate limiting", async () => {
    const user = userEvent.setup();
    vi.spyOn(integrations, "searchAuthors").mockRejectedValue(new ApiError(429, "slow down"));
    render(<UnverifiedImportCard />);
    await user.type(await screen.findByLabelText("Your name"), "Ada{enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many searches");
  });

  it("validates a pasted iD before importing and imports a valid one", async () => {
    const user = userEvent.setup();
    const claim = vi.spyOn(integrations, "claimIdentity");
    render(<UnverifiedImportCard />);
    await user.click(await screen.findByLabelText("Paste my ORCID iD"));
    const input = screen.getByLabelText("ORCID iD");
    expect(screen.getByRole("button", { name: "Import (unverified)" })).toBeDisabled();
    await user.type(input, "0000-0002-1825-0098");
    await user.tab();
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText(/not a valid ORCID iD/)).toBeInTheDocument();
    expect(claim).not.toHaveBeenCalled();
    await user.clear(input);
    await user.type(input, "0000-0002-1825-0097");
    await user.click(screen.getByRole("button", { name: "Import (unverified)" }));
    await waitFor(() => expect(claim).toHaveBeenCalledWith("0000-0002-1825-0097", ""));
    expect(await screen.findByText("Linked identity (unverified)")).toBeInTheDocument();
  });

  it("renders untrusted author text as text, never markup", async () => {
    const user = userEvent.setup();
    vi.spyOn(integrations, "searchAuthors").mockResolvedValue({ results: [
      { id: "A1234", display_name: "<img src=x onerror=alert(1)>", orcid: null, works_count: 1, institution: "<b>Uni</b>", topics: [] }] });
    const { container } = render(<UnverifiedImportCard />);
    await user.type(await screen.findByLabelText("Your name"), "xx{enter}");
    expect(await screen.findByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
  });

  it("explains the one-claim rule in the member's language, not the server's English", async () => {
    const user = userEvent.setup();
    vi.spyOn(integrations, "claimIdentity").mockRejectedValue(new ApiError(409, "server english text"));
    render(<UnverifiedImportCard />);
    await user.click(await screen.findByLabelText("Paste my ORCID iD"));
    await user.type(screen.getByLabelText("ORCID iD"), "0000-0002-1825-0097");
    await user.click(screen.getByRole("button", { name: "Import (unverified)" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You can link one unverified identity at a time");
    expect(screen.queryByText(/server english text/)).toBeNull();
  });

  it("says what is sent to OpenAlex and how unverified works are used, and promises no upgrade", async () => {
    render(<UnverifiedImportCard />);
    expect(await screen.findByText(/sends only the name you type to OpenAlex/)).toBeInTheDocument();
    expect(screen.getByText(/never used to tell other members that you share co-authors/)).toBeInTheDocument();
    expect(screen.queryByText(/upgrades it/)).toBeNull();
  });

  it("gives every control at least a 44 px target", async () => {
    render(<UnverifiedImportCard />);
    for (const el of [await screen.findByLabelText("Your name"), screen.getByRole("button", { name: "Search" })]) {
      expect(el).toHaveStyle({ minHeight: "44px" });
    }
  });
});

describe("ProfileView labels", () => {
  it("shows unverified where verified imports show verified", () => {
    const p = { user_id: "u", display_name: "A", bio: "", fields: [], methods: [], topics: [], goals: [], languages: [], open_questions: [], links: {} } as never;
    render(<ProfileView p={p} works={[{ title: "Mine", unverified: true }, { title: "Signed", verified: true }]} />);
    expect(screen.getByText("unverified")).toBeInTheDocument();
    expect(screen.getByText("verified")).toBeInTheDocument();
  });

  it("uses the French labels in French", () => {
    setLang("fr");
    try {
      const p = { user_id: "u", display_name: "A", bio: "", fields: [], methods: [], topics: [], goals: [], languages: [], open_questions: [], links: {} } as never;
      render(<ProfileView p={p} works={[{ title: "Mine", unverified: true }, { title: "Signed", verified: true }]} />);
      expect(screen.getByText("non vérifié")).toBeInTheDocument();
      expect(screen.getByText("vérifié")).toBeInTheDocument();
    } finally {
      setLang("en");
    }
  });
});
