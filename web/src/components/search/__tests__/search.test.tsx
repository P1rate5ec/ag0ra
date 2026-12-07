import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { search, searchHref, isSearchType } from "@/lib/api/search";
import { FOCUS_SEARCH_EVENT, SearchBox } from "../SearchBox";
import SearchPage from "@/app/(app)/search/page";

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), params: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: nav.replace }),
  usePathname: () => "/search",
  useSearchParams: () => nav.params,
}));

beforeEach(() => {
  setMockMode(true);
  resetMock();
  nav.push.mockReset();
  nav.replace.mockReset();
  nav.params = new URLSearchParams();
});

describe("search client", () => {
  it("builds links and checks types", () => {
    expect(searchHref(" kelp ")).toBe("/search?q=kelp");
    expect(searchHref("a b", "people")).toBe("/search?q=a+b&type=people");
    expect(isSearchType("papers")).toBe(true);
    expect(isSearchType("nope")).toBe(false);
  });

  it("mock returns typed results with plain snippets", async () => {
    const r = await search.query("bayesian", "all");
    expect(r.results.length).toBeGreaterThan(0);
    expect(new Set(r.results.map((x) => x.type))).toEqual(new Set(["people", "groups", "posts", "papers", "messages"]));
    for (const x of r.results) expect(Object.keys(x)).toEqual(expect.arrayContaining(["type", "id", "title", "snippet", "url", "score"]));
    expect((await search.query("b")).results).toEqual([]);
  });
});

describe("SearchBox", () => {
  it("goes to /search on Enter and ignores a blank query", async () => {
    const user = userEvent.setup();
    render(<SearchBox compact />);
    const box = screen.getByRole("searchbox", { name: "Search Agora" });
    await user.type(box, "   {Enter}");
    expect(nav.push).not.toHaveBeenCalled();
    await user.clear(box);
    await user.type(box, "plankton{Enter}");
    expect(nav.push).toHaveBeenCalledWith("/search?q=plankton");
  });

  it("focuses itself on the agora:focus-search event and Escape clears it", async () => {
    const user = userEvent.setup();
    render(<SearchBox compact initialQuery="old" />);
    const box = screen.getByRole("searchbox", { name: "Search Agora" });
    expect(box).not.toHaveFocus();
    act(() => { window.dispatchEvent(new Event(FOCUS_SEARCH_EVENT)); });
    expect(box).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(box).toHaveValue("");
  });
});

describe("Search page", () => {
  it("asks for a query when there is none", () => {
    render(<SearchPage />);
    expect(screen.getByText(/Search for a name, a topic/)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "All" })).toHaveAttribute("aria-selected", "true");
  });

  it("shows grouped results for all types with escaped snippets", async () => {
    nav.params = new URLSearchParams({ q: "plankton" });
    render(<SearchPage />);
    expect(await screen.findByRole("heading", { name: "Groups" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Plankton Modelling" })).toHaveAttribute("href", "/chats/g_plankton");
    const paper = screen.getByRole("link", { name: /Bayesian calibration of individual-based plankton models/ });
    expect(paper).toHaveAttribute("target", "_blank");
    expect(paper).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByRole("searchbox")).toHaveValue("plankton");
  });

  it("filters to one tab from the URL and moves between tabs with the keyboard", async () => {
    nav.params = new URLSearchParams({ q: "bayesian", type: "people" });
    const user = userEvent.setup();
    render(<SearchPage />);
    const list = await screen.findByRole("list", { name: "People" });
    expect(within(list).getByRole("link", { name: "Sofía Ramírez" })).toHaveAttribute("href", "/profile/u_sofia");
    expect(screen.queryByRole("heading", { name: "Groups" })).toBeNull();
    const tab = screen.getByRole("tab", { name: "People" });
    tab.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Groups" })).toHaveFocus();
    expect(nav.replace).toHaveBeenLastCalledWith("/search?q=bayesian&type=groups");
    await user.keyboard("{Home}");
    expect(nav.replace).toHaveBeenLastCalledWith("/search?q=bayesian");
  });

  it("shows an empty state", async () => {
    nav.params = new URLSearchParams({ q: "zzzzqx" });
    render(<SearchPage />);
    expect(await screen.findByText(/No matches for “zzzzqx”/)).toBeInTheDocument();
  });

  it("shows an error with a retry button", async () => {
    nav.params = new URLSearchParams({ q: "error" });
    render(<SearchPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Search did not work/);
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("asks for two characters", () => {
    nav.params = new URLSearchParams({ q: "a" });
    render(<SearchPage />);
    expect(screen.getByText(/at least 2 characters/)).toBeInTheDocument();
  });
});
