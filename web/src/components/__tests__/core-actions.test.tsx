/** Launch core actions: a post can be reported, and a refused or failed action is shown with the reason (Kimi UI
 * gate 6), never swallowed. */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError, setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { moderation } from "@/lib/api/moderation";
import { notifications, requests } from "@/lib/api";
import { safety } from "@/lib/api/safety";
import { feed } from "@/lib/api/feed";
import { StatusCard } from "../StatusCard";
import { BlockReport } from "../BlockReport";
import RequestsPage from "@/app/(app)/requests/page";
import NotificationsPage from "@/app/(app)/notifications/page";
import SettingsPage from "@/app/(app)/settings/page";
import { profile } from "@/lib/api/profile";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { setSession, devSession } from "@/lib/auth/session";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/home", useSearchParams: () => new URLSearchParams() }));

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => { vi.restoreAllMocks(); });

const post = { id: "s42", account_id: "m1", text: "A post by Lin", created_at: new Date().toISOString(), author: { user_id: "u_lin", display_name: "Lin" } };

describe("report a post", () => {
  it("someone else's post can be reported as a feed_status, without naming its author", async () => {
    const spy = vi.spyOn(moderation, "report");
    const user = userEvent.setup();
    render(<StatusCard s={post} />);
    await user.click(screen.getByRole("button", { name: /Report this post by Lin/ }));
    await user.selectOptions(screen.getByLabelText("Reason"), "harassment");
    await user.click(screen.getByRole("button", { name: "Send report" }));
    expect(await screen.findByText(/moderators will review this post/)).toBeInTheDocument();
    expect(spy).toHaveBeenCalledWith({ kind: "feed_status", target_id: "s42", reason: "harassment", details: undefined });
    expect(screen.queryByRole("button", { name: /Report this post/ })).toBeNull();
  });

  it("your own post has no Report button", () => {
    render(<StatusCard s={{ ...post, mine: true }} />);
    expect(screen.queryByRole("button", { name: /Report this post/ })).toBeNull();
  });

  it("a failed report says so and keeps the form", async () => {
    vi.spyOn(moderation, "report").mockRejectedValue(new ApiError(0, "Could not reach Agora."));
    const user = userEvent.setup();
    render(<StatusCard s={post} />);
    await user.click(screen.getByRole("button", { name: /Report this post/ }));
    await user.click(screen.getByRole("button", { name: "Send report" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not send the report. Could not reach Agora.");
    expect(screen.getByRole("button", { name: "Send report" })).toBeInTheDocument();
  });
});

describe("reply to a post", () => {
  it("says the reply was posted after the reply box closes", async () => {
    const spy = vi.spyOn(feed, "reply").mockResolvedValue({ status_id: "s43", visibility: "public" });
    const user = userEvent.setup();
    render(<StatusCard s={post} />);
    await user.click(screen.getByRole("button", { name: /^Reply/ }));
    await user.type(screen.getByLabelText("Your reply"), "Which sites?");
    await user.click(screen.getByRole("button", { name: "Reply" }));
    expect(await screen.findByText("Reply posted.")).toHaveAttribute("role", "status");
    expect(screen.queryByLabelText("Your reply")).toBeNull();
    expect(spy).toHaveBeenCalledWith("s42", expect.objectContaining({ text: "Which sites?" }));
    expect(screen.getByRole("button", { name: /^Reply/ })).toHaveTextContent("1");
  });
});

describe("failed actions are visible", () => {
  it("Requests: a refused accept shows why", async () => {
    vi.spyOn(requests, "accept").mockRejectedValue(new ApiError(403, "This member blocked you."));
    const user = userEvent.setup();
    render(<RequestsPage />);
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This member blocked you.");
    expect(screen.getByRole("button", { name: "Accept" })).toBeInTheDocument();
  });

  it("Notifications: a failed mark-all-read shows why", async () => {
    vi.spyOn(notifications, "markAllRead").mockRejectedValue(new ApiError(0, "Could not reach Agora."));
    const user = userEvent.setup();
    render(<NotificationsPage />);
    await screen.findAllByRole("button", { name: /Mark read/ });
    await user.click(screen.getByRole("button", { name: "Mark all read" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach Agora.");
  });

  it("Block and mute failures are shown, and the state does not change", async () => {
    vi.spyOn(safety, "mute").mockRejectedValue(new ApiError(500, "Server error"));
    vi.spyOn(moderation, "block").mockRejectedValue(new ApiError(0, "Could not reach Agora."));
    const user = userEvent.setup();
    render(<BlockReport targetId="u_lin" userId="u_lin" name="Lin" />);
    await user.click(screen.getByRole("button", { name: "Mute" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not change mute. Server error");
    expect(screen.getByRole("button", { name: "Mute" })).toHaveAttribute("aria-pressed", "false");
    await user.click(screen.getByRole("button", { name: "Block" }));
    await user.click(screen.getByRole("button", { name: "Block Lin" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not block Lin. Could not reach Agora.");
    expect(screen.queryByRole("button", { name: "Blocked" })).toBeNull();
  });
});

describe("Settings at launch", () => {
  it("lists no notification kinds of switched-off features, and a failed save says why", async () => {
    setSession(devSession("u_ada"));
    vi.spyOn(profile, "update").mockRejectedValue(new ApiError(0, "Could not reach Agora."));
    const user = userEvent.setup();
    render(<AuthProvider><SettingsPage /></AuthProvider>);
    await user.click(await screen.findByRole("button", { name: "Save privacy" }));
    expect(await screen.findByText("Could not reach Agora.")).toHaveAttribute("role", "alert");
    await screen.findByRole("button", { name: "Save notifications" });
    expect(screen.queryByText(/escrow|Deals:/i)).toBeNull();
  });
});
