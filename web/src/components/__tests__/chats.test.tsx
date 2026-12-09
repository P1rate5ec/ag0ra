// Chats screen (Kimi V1 Phase 2 item 4, UI gate 8, acceptance C2): previews, unread state, exact deep links,
// provisioning status. Unread state lives on the server (mock: chat mock state), so it survives a re-mount ("reload")
// and is the same from every entry point (nav badge, notifications, the list).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { setMockChatAccount } from "@/lib/api/mock/chat";
import { chat } from "@/lib/api/chat";
import { config } from "@/lib/config";
import { ChatList } from "../ChatList";
import { BottomNav } from "../MobileNav";
import { notificationLink } from "@/lib/api/notifications";
import { chatsHref, narrowUrl } from "@/lib/chatLinks";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  usePathname: () => "/chats", useSearchParams: () => search, useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

beforeEach(() => { setMockMode(true); resetMock(); search = new URLSearchParams(); });
afterEach(() => { setMockMode(null); vi.restoreAllMocks(); });

const card = async (title: RegExp) => (await screen.findByRole("article", { name: title }));

describe("chat list", () => {
  it("shows previews, times and unread counts, not just links", async () => {
    render(<ChatList />);
    const dm = await card(/Lin Haoran/);
    expect(within(dm).getByTestId("chat-preview")).toHaveTextContent("Lin Haoran: Shared the IMEX notebook");
    expect(within(dm).getByLabelText("2 unread")).toBeInTheDocument();
    expect(dm.querySelector("time")).toHaveAttribute("dateTime");
    expect(screen.getByLabelText("3 unread in total")).toBeInTheDocument();
  });

  it("links open the exact conversation in the chat app", async () => {
    render(<ChatList />);
    const grp = await card(/Bayesian Methods Reading Group/);
    expect(within(grp).getByRole("link", { name: /Open conversation: Bayesian/ }))
      .toHaveAttribute("href", `${config.chatUrl}/#narrow/channel/31-bayesian-methods-ab12cd34`);
    expect(within(grp).getByRole("link", { name: "week 5" }))
      .toHaveAttribute("href", `${config.chatUrl}/#narrow/channel/31-bayesian-methods-ab12cd34/topic/week.205/near/880`);
    expect(within(await card(/Lin Haoran/)).getByRole("link", { name: /Open conversation/ }))
      .toHaveAttribute("href", `${config.chatUrl}/#narrow/dm/12,99-group`);
  });

  it("opening a conversation marks it read, and that survives a reload", async () => {
    const mark = vi.spyOn(chat, "markRead");
    const { unmount } = render(<ChatList />);
    const dm = await card(/Lin Haoran/);
    const link = within(dm).getByRole("link", { name: /Open conversation/ });
    link.addEventListener("click", (e) => e.preventDefault()); // jsdom: do not navigate
    await userEvent.click(link);
    expect(mark).toHaveBeenCalledWith("dm:12,31,99", "905");
    expect(within(dm).queryByLabelText(/unread/)).toBeNull();
    unmount();
    render(<ChatList />); // reload: state comes from the server again
    expect(within(await card(/Lin Haoran/)).queryByLabelText(/unread/)).toBeNull();
    expect(within(await card(/Bayesian/)).getByLabelText("1 unread")).toBeInTheDocument();
    expect((await chat.unread()).total).toBe(1); // the nav badge reads the same state
  });

  it("mark all read clears every badge", async () => {
    render(<ChatList />);
    await userEvent.click(await screen.findByRole("button", { name: "Mark all read" }));
    await vi.waitFor(() => expect(screen.queryByLabelText(/unread/)).toBeNull());
  });

  it("lands on the conversation from a notification link", async () => {
    const href = notificationLink({ id: "n1", kind: "chat.message", source: "chat", title: "New message", body: "",
      data: { conversation_id: "dm:12,31,99", message_id: "905" }, read: false, created_at: "" });
    expect(href).toBe(chatsHref("dm:12,31,99"));
    expect(href).toBe("/chats?c=dm%3A12%2C31%2C99");
    render(<ChatList focus="dm:12,31,99" />);
    const dm = await card(/Lin Haoran/);
    expect(dm).toHaveAttribute("data-focused", "true");
    await vi.waitFor(() => expect(document.activeElement).toBe(dm));
  });

  it("shows pending set-up with a retry", async () => {
    setMockChatAccount("failed");
    const retry = vi.spyOn(chat, "retry");
    render(<ChatList />);
    const box = await screen.findByTestId("chat-setup");
    expect(box).toHaveTextContent(/could not set up your chat account/);
    await userEvent.click(within(box).getByRole("button", { name: "Retry set-up" }));
    expect(retry).toHaveBeenCalled();
    await vi.waitFor(() => expect(screen.queryByTestId("chat-setup")).toBeNull());
  });

  it("an unreachable chat engine is said, with a retry, not an endless spinner", async () => {
    vi.spyOn(chat, "conversations").mockResolvedValue({
      account: { status: "ready", attempts: 1, last_attempt_at: null, can_retry: false }, engine: "unreachable",
      unread_source: "agora", chat_url: null, total_unread: 0,
      conversations: [{ conversation_id: "31", kind: "group", title: "Bayesian Methods Reading Group", group_id: "g_bayes",
        user_ids: [], membership: "member", available: false, last_message: null, unread: 0, unread_capped: false,
        narrow: "#narrow/channel/31", url: null, latest_narrow: null, latest_url: null }],
    });
    render(<ChatList />);
    expect(await screen.findByText(/Chat is not answering right now/)).toBeInTheDocument();
    expect(screen.getByText("Preview unavailable right now")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Try again" }).length).toBeGreaterThan(0);
  });

  it("a load failure shows an error with retry", async () => {
    vi.spyOn(chat, "conversations").mockRejectedValue(new Error("network down"));
    render(<ChatList />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Could not load your conversations: network down/);
  });
});

describe("chat links and badges", () => {
  it("prefers the server's absolute URL and never builds a link from a non-narrow", () => {
    expect(narrowUrl("#narrow/channel/1", "https://chat.example.org/#narrow/channel/1")).toBe("https://chat.example.org/#narrow/channel/1");
    expect(narrowUrl("#narrow/channel/1", null)).toBe(`${config.chatUrl}/#narrow/channel/1`);
    expect(narrowUrl("javascript:alert(1)", "javascript:alert(1)")).toBe(`${config.chatUrl}/#inbox`);
  });
  it("the mobile Chats tab announces unread chat messages", () => {
    render(<BottomNav pathname="/home" unread={0} chatUnread={4} />);
    expect(screen.getByRole("link", { name: /4 unread/ })).toHaveAttribute("href", "/chats");
  });
});
