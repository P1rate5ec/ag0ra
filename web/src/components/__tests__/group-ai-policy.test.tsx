import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import { groups } from "@/lib/api";
import GroupPage from "@/app/(app)/chats/[groupId]/page";
import ChatsPage from "@/app/(app)/chats/page";
import { CHAT_PRIVACY_TEXT } from "../ChatPrivacyNote";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ groupId: "g_bayes" }), useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/chats", useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => { setMockMode(null); vi.restoreAllMocks(); });

describe("group AI policy: reading and posting are separate opt-ins", () => {
  it("setAiPolicy sends confirm_post only for post, and the API (mock) refuses post without it", async () => {
    const { http } = await import("@/lib/api/http");
    const put = vi.spyOn(http, "put");
    await groups.setAiPolicy("g_bayes", "read");
    expect(put).toHaveBeenLastCalledWith("/groups/g_bayes/ai-policy", { ai_policy: "read" });
    await groups.setAiPolicy("g_bayes", "post");
    expect(put).toHaveBeenLastCalledWith("/groups/g_bayes/ai-policy", { ai_policy: "post", confirm_post: true });
    put.mockRestore();
    await expect(http.put("/groups/g_bayes/ai-policy", { ai_policy: "post" })).rejects.toThrow(/confirm_post/);
  });

  it("lets an admin turn posting off and on again with a warning", async () => {
    const user = userEvent.setup();
    const set = vi.spyOn(groups, "setAiPolicy");
    render(<GroupPage />);
    const read = await screen.findByLabelText("Let AI agents read this group");
    const post = screen.getByLabelText("Also let AI agents post in this group");
    expect(read).toBeChecked();
    expect(post).toBeChecked();
    expect(screen.getByRole("alert")).toHaveTextContent(/separate opt-in/);
    await user.click(post);
    expect(post).not.toBeChecked();
    await user.click(screen.getByRole("button", { name: "Save policy" }));
    expect(set).toHaveBeenLastCalledWith("g_bayes", "read");
    await user.click(read);
    expect(post).toBeDisabled();
    await user.click(read);
    await user.click(post);
    await user.click(screen.getByRole("button", { name: "Save policy" }));
    expect(set).toHaveBeenLastCalledWith("g_bayes", "post");
    expect(await screen.findByRole("status")).toHaveTextContent("AI policy saved.");
    expect(mockDb().groups.find((g) => g.id === "g_bayes")?.ai_policy).toBe("post");
  });

  it("new groups start humans-only", async () => {
    const user = userEvent.setup();
    const create = vi.spyOn(groups, "create");
    render(<ChatsPage />);
    await user.click(await screen.findByRole("button", { name: "New group" }));
    expect(screen.getByLabelText("Let AI agents read this group")).not.toBeChecked();
    await user.type(screen.getByLabelText("Group name"), "Soil lab");
    await user.click(screen.getByRole("button", { name: "Create group" }));
    await vi.waitFor(() => expect(create).toHaveBeenCalledWith(expect.objectContaining({ ai_policy: "humans_only" })));
  });
});

describe("group chat privacy label (OPSEC P0-2)", () => {
  it("is shown on the chats list and on a group page, without naming the chat engine", async () => {
    const { unmount } = render(<ChatsPage />);
    expect(await screen.findByTestId("chat-privacy")).toHaveTextContent(CHAT_PRIVACY_TEXT);
    unmount();
    render(<GroupPage />);
    expect(await screen.findByTestId("chat-privacy")).toHaveTextContent(CHAT_PRIVACY_TEXT);
    expect(document.body.textContent).not.toMatch(/zulip/i);
  });
});

describe("AI consent prompt (review safety #5)", () => {
  it("tells a member who has not turned AI on that AI does not read them, and hides once they have", async () => {
    const { agents } = await import("@/lib/api");
    const { unmount } = render(<GroupPage />);
    const prompt = await screen.findByTestId("ai-consent-prompt");
    expect(prompt).toHaveTextContent(/does not read your messages/);
    expect(screen.getByRole("link", { name: /Turn AI features on/ })).toHaveAttribute("href", "/settings#ai");
    unmount();
    await agents.update({ ai_opt_in: true });
    render(<GroupPage />);
    await screen.findByLabelText("Let AI agents read this group");
    await vi.waitFor(() => expect(screen.queryByTestId("ai-consent-prompt")).toBeNull());
  });
});
