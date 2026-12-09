/** Moderation page, web side of third-pass N10 (staff step-up) and N11 (moderator names a chat message's author). */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ApiError } from "@/lib/api/http";
import type { Report } from "@/lib/api/moderation";
import { devSession, resetSessionStoreForTests, setSession } from "@/lib/auth/session";

const queue = vi.fn();
const resolve = vi.fn();
vi.mock("@/lib/api", () => ({ moderation: { queue: () => queue(), resolve: (...a: unknown[]) => resolve(...a) } }));
const fresh = vi.fn();
vi.mock("@/lib/auth/stepUp", async (orig) => ({ ...(await orig<typeof import("@/lib/auth/stepUp")>()),
  startFreshSignIn: () => fresh() }));

import ModerationPage from "@/app/(app)/moderation/page";

const chatReport: Report = { id: "r1", kind: "chat_message", target_id: "m42", reason: "harassment", status: "open",
  created_at: new Date().toISOString(), claimed_user_id: "u_claimed", target_user_id: null };

beforeEach(() => {
  resetSessionStoreForTests();
  queue.mockReset(); resolve.mockReset(); fresh.mockReset();
});

describe("moderation page", () => {
  it("asks for the chat message's author before acting, and sends it as target_user_id", async () => {
    setSession(devSession("u_mod:moderator"));
    queue.mockResolvedValue([chatReport]);
    resolve.mockResolvedValue({ ...chatReport, status: "resolved" });
    const user = userEvent.setup();
    render(<ModerationPage />);
    const field = await screen.findByLabelText("Author of the reported content");
    expect(screen.getByText(/The reporter named u_claimed \(not verified/)).toBeInTheDocument();
    expect(field).toHaveValue(""); // the reporter's claim is never filled in for the moderator
    await user.click(screen.getByRole("button", { name: "Warn" }));
    expect(resolve).not.toHaveBeenCalled();
    expect(screen.getByRole("alert")).toHaveTextContent(/Name the author first/);
    await user.type(field, "u_author");
    await user.click(screen.getByRole("button", { name: "Warn" }));
    expect(resolve).toHaveBeenCalledWith("r1", "warn", "", "u_author");
  });

  it("dismiss needs no author; bound reports show no author field", async () => {
    setSession(devSession("u_mod:moderator"));
    queue.mockResolvedValue([{ ...chatReport, kind: "user", target_user_id: "u_x" }]);
    resolve.mockResolvedValue({ ...chatReport, status: "resolved" });
    const user = userEvent.setup();
    render(<ModerationPage />);
    await screen.findByRole("button", { name: "Dismiss" });
    expect(screen.queryByLabelText("Author of the reported content")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(resolve).toHaveBeenCalledWith("r1", "dismiss", "", undefined);
  });

  it("a staff member whose role the API withheld (403) is offered a two-step sign-in", async () => {
    setSession(devSession("u_mod:moderator"));
    queue.mockRejectedValue(new ApiError(403, "moderators only"));
    const user = userEvent.setup();
    render(<ModerationPage />);
    expect(await screen.findByText(/recent two-step sign-in/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Sign in again" }));
    expect(fresh).toHaveBeenCalledOnce();
  });

  it("a non-staff member's 403 is a plain error, not a step-up", async () => {
    setSession(devSession("u_member"));
    queue.mockRejectedValue(new ApiError(403, "moderators only"));
    render(<ModerationPage />);
    expect(await screen.findByText("moderators only")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign in again" })).toBeNull();
  });

  it("a 403 on an action (role withheld mid-session) shows the step-up on that report", async () => {
    setSession(devSession("u_mod:moderator"));
    queue.mockResolvedValue([{ ...chatReport, kind: "user", target_user_id: "u_x" }]);
    resolve.mockRejectedValue(new ApiError(403, "moderators only"));
    const user = userEvent.setup();
    render(<ModerationPage />);
    await user.click(await screen.findByRole("button", { name: "Warn" }));
    expect(await screen.findByRole("button", { name: "Sign in again" })).toBeInTheDocument();
  });
});
