import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import SignInPage from "@/app/signin/page";
import RequestsPage from "@/app/(app)/requests/page";
import DiscoverPage from "@/app/(app)/discover/page";
import { StatusCard } from "../StatusCard";
import { AppShell } from "../AppShell";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { setSession, devSession } from "@/lib/auth/session";

const push = vi.fn();
const replace = vi.fn();
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, replace }), usePathname: () => "/home", useSearchParams: () => new URLSearchParams() }));

beforeEach(() => { setMockMode(true); resetMock(); push.mockReset(); });

describe("Requests screen", () => {
  it("accepts an incoming request and shows the intro call with a fit rating", async () => {
    const user = userEvent.setup();
    render(<RequestsPage />);
    expect(await screen.findByText("Sofía Ramírez")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Accept" }));
    expect(await screen.findByRole("link", { name: /Join the video call/ })).toHaveAttribute("href", "https://meet.jit.si/agora-demo");
    await user.click(screen.getByRole("button", { name: "Yes" }));
    expect(await screen.findByText(/rating helps matching/)).toBeInTheDocument();
  });

  it("keeps the call link for an accepted request after a reload (it is no longer in the pending lists)", async () => {
    mockDb().requests.forEach((r) => { r.status = "accepted"; });
    render(<RequestsPage />);
    const link = await screen.findByRole("link", { name: /Join the video call/ });
    expect(link).toHaveAttribute("href", "/meet/interview/iv1");
    expect(link).not.toHaveAttribute("target");  // same tab: a noopener tab would not get the session
    expect(screen.getByRole("region", { name: "Intro calls" })).toHaveTextContent("Ada Lovelace");
  });
});

describe("Discover screen", () => {
  it("shows the Collision of the Week and removes a skipped card", async () => {
    const user = userEvent.setup();
    render(<DiscoverPage />);
    expect(await screen.findByText(/Collision of the Week/)).toBeInTheDocument();
    const cards = await screen.findAllByRole("article");
    expect(cards.length).toBe(3);
    await user.click(screen.getAllByRole("button", { name: "Skip" })[0]!);
    expect(await screen.findByText(/Skipped/)).toBeInTheDocument();
    expect(screen.getAllByRole("article").length).toBe(2);
  });
});

describe("StatusCard", () => {
  it("renders post text as plain text and opens a discussion group", async () => {
    const user = userEvent.setup();
    render(<StatusCard s={{ id: "s9", account_id: "m1", text: "<b>not html</b>", created_at: new Date().toISOString(), author: { user_id: "u_lin", display_name: "Lin" } }} />);
    expect(screen.getByText("<b>not html</b>")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Discuss/ }));
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/chats/g_bayes"));
  });
});

describe("AppShell", () => {
  it("shows MVP nav, staff-only moderation, unread badge and reserved later routes", async () => {
    setSession(devSession("u_ada:moderator"));
    render(<AuthProvider><AppShell><p>content</p></AppShell></AuthProvider>);
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(nav).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Moderation" })).toHaveAttribute("href", "/moderation");
    expect(await screen.findByLabelText("2 unread")).toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: "Home" })).toHaveAttribute("aria-current", "page");
    // Non-core tools are not linked at launch (GET /v1/features; release-nav.test.tsx covers enabled ones).
    expect(screen.queryByRole("link", { name: /Idea Vault/ })).toBeNull();
  });

  it("mobile shell: five-item bottom nav, unread dot label, and a menu drawer that closes on Escape (Kimi M7)", async () => {
    setSession(devSession("u_ada"));
    const user = userEvent.setup();
    render(<AuthProvider><AppShell><p>content</p></AppShell></AuthProvider>);
    const bottom = await screen.findByRole("navigation", { name: "Primary" });
    const links = within(bottom).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/home", "/discover", "/requests", "/chats", "/notifications"]);
    expect(within(bottom).getByRole("link", { name: "Home" })).toHaveAttribute("aria-current", "page");
    expect(await within(bottom).findByRole("link", { name: "Alerts, 2 unread" })).toHaveAttribute("href", "/notifications");
    const menu = screen.getByRole("button", { name: "Menu" });
    expect(menu).toHaveAttribute("aria-expanded", "false");
    expect(menu).toHaveAttribute("aria-controls", "app-drawer");
    await user.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: "Close menu" })).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(menu).toHaveAttribute("aria-expanded", "false");
    expect(menu).toHaveFocus();
    // Every main-nav destination and the tools stay reachable from the drawer.
    const main = screen.getByRole("navigation", { name: "Main" });
    expect(within(main).getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
    expect(within(main).getByRole("link", { name: /All tools/ })).toHaveAttribute("href", "/tools");
  });

  it("hides moderation for regular users", async () => {
    setSession(devSession("u_ada"));
    render(<AuthProvider><AppShell><p>content</p></AppShell></AuthProvider>);
    await screen.findByText("content");
    await screen.findByText(/Signed in as Ada Okafor/);
    expect(screen.queryByRole("link", { name: "Moderation" })).toBeNull();
  });
});

describe("Sign-in age check", () => {
  it("asks for a date of birth, never mentions an age, and continues", async () => {
    setSession(devSession("u_ada"));
    mockDb().me = { ...mockDb().me, adult_confirmed: false, age_checked: false };
    const user = userEvent.setup();
    const { container } = render(<AuthProvider><SignInPage /></AuthProvider>);
    await screen.findByLabelText("Date of birth");
    expect(container.textContent).not.toMatch(/18|adult/i);
    await user.type(screen.getByLabelText("Date of birth"), "2010-03-04");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/home"));
    expect(mockDb().me.age_checked).toBe(true);
    expect(mockDb().me.adult_confirmed).toBe(false);
  });

  it("a member who already did the check never sees the form, not even while their account loads", async () => {
    setSession(devSession("u_ada"));
    replace.mockReset();
    render(<AuthProvider><SignInPage /></AuthProvider>);
    expect(screen.queryByLabelText("Date of birth")).toBeNull();
    await vi.waitFor(() => expect(replace).toHaveBeenCalled());
    expect(screen.queryByLabelText("Date of birth")).toBeNull();
  });

  it("refuses under 13 with a neutral message", async () => {
    setSession(devSession("u_ada"));
    mockDb().me = { ...mockDb().me, adult_confirmed: false, age_checked: false };
    const user = userEvent.setup();
    render(<AuthProvider><SignInPage /></AuthProvider>);
    const y = new Date().getFullYear() - 8;
    await user.type(await screen.findByLabelText("Date of birth"), `${y}-01-01`);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/can't create an Agora account/);
    expect(mockDb().me.age_checked).toBe(false);
  });
});
