// Signed invite links, join previews, membership states, bans and the public directory (Kimi M10, plan Phase 2
// items 5 and 6, UI gates 6 and 9 and acceptance criterion C3).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { GroupAdminPanel, JoinGroupForm } from "../../GroupMembership";
import { GroupDirectory } from "../GroupDirectory";
import { MembershipBadge, MyMembershipStates } from "../MembershipState";
import { GroupBans } from "../GroupBans";
import { groups } from "@/lib/api";
import { ApiError, setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { SearchResultsView } from "@/components/search/SearchResults";
import type { LinkPreview } from "@/lib/api/groups";

const TOKEN = "0123456789abcdef0123456789abcdef.AbCdEfGhIjKlMnOpQrStUvWxYz012345";
const ACTIVE: LinkPreview = {
  status: "active", expires_at: "2027-01-01T00:00:00Z", my_state: "none",
  group: { id: null, name: "Soil Carbon Working Group", description: "", member_count: 6, visibility: "private" },
};

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => { setMockMode(null); vi.restoreAllMocks(); vi.useRealTimers(); });

describe("signed invite links: preview and join", () => {
  it("shows the preview from /join/<token> and joins at once", async () => {
    const pv = vi.spyOn(groups, "previewLink").mockResolvedValue(ACTIVE);
    const accept = vi.spyOn(groups, "acceptLink").mockResolvedValue({ status: "member", group_id: "g_soil" });
    const ask = vi.spyOn(groups, "requestJoin");
    render(<JoinGroupForm initialRef={TOKEN} fromLink />);
    expect(await screen.findByRole("heading", { name: "Soil Carbon Working Group" })).toBeInTheDocument();
    expect(pv).toHaveBeenCalledWith(TOKEN);
    expect(screen.getByText("6 members")).toBeInTheDocument();
    expect(screen.getByText("Private group")).toBeInTheDocument();
    expect(screen.getByText(/not end-to-end encrypted/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Join Soil Carbon Working Group" }));
    expect(accept).toHaveBeenCalledWith(TOKEN);
    expect(await screen.findByRole("status")).toHaveTextContent("You joined Soil Carbon Working Group.");
    expect(screen.getByRole("link", { name: "Open the group" })).toHaveAttribute("href", "/chats/g_soil");
    expect(screen.getByText("Member")).toBeInTheDocument();
    expect(ask).not.toHaveBeenCalled();
  });

  it.each([
    ["expired", /has expired/],
    ["revoked", /turned off by a group admin/],
    ["used_up", /already been used/],
    ["not_allowed", /cannot join this group/],
  ] as const)("explains a %s link and offers no join button", async (status, text) => {
    vi.spyOn(groups, "previewLink").mockResolvedValue({ status, expires_at: "2026-01-01T00:00:00Z", group: null, my_state: null });
    render(<JoinGroupForm initialRef={TOKEN} fromLink />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Join/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Browse public groups" })).toHaveAttribute("href", "/groups/explore");
  });

  it("treats an unknown or forged link as not working", async () => {
    vi.spyOn(groups, "previewLink").mockRejectedValue(new ApiError(404, "invite link not found"));
    render(<JoinGroupForm initialRef={TOKEN} fromLink />);
    expect(await screen.findByRole("heading", { name: "This invite link does not work" })).toBeInTheDocument();
  });

  it("shows a retry on a network error (gate 6)", async () => {
    const pv = vi.spyOn(groups, "previewLink").mockRejectedValueOnce(new Error("offline")).mockResolvedValue(ACTIVE);
    render(<JoinGroupForm initialRef={TOKEN} fromLink />);
    expect(await screen.findByRole("alert")).toHaveTextContent("offline");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Soil Carbon Working Group" })).toBeInTheDocument();
    expect(pv).toHaveBeenCalledTimes(2);
  });

  it("shows a join error from the server", async () => {
    vi.spyOn(groups, "previewLink").mockResolvedValue(ACTIVE);
    vi.spyOn(groups, "acceptLink").mockRejectedValue(new ApiError(409, "group is full (limit 12)"));
    render(<JoinGroupForm initialRef={TOKEN} fromLink />);
    await userEvent.click(await screen.findByRole("button", { name: /Join Soil/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("group is full");
  });

  it("opens the preview when a signed link is pasted into the join form (C3)", async () => {
    vi.spyOn(groups, "previewLink").mockResolvedValue(ACTIVE);
    const ask = vi.spyOn(groups, "requestJoin");
    render(<JoinGroupForm />);
    await userEvent.click(screen.getByLabelText("Invite link or group name"));
    await userEvent.paste(`https://agora.example/join/${TOKEN}`);
    await userEvent.click(screen.getByRole("button", { name: "Open invite" }));
    expect(await screen.findByRole("heading", { name: "Soil Carbon Working Group" })).toBeInTheDocument();
    expect(ask).not.toHaveBeenCalled();
  });
});

describe("old /join/<group id> links show the group's card and state", () => {
  it("public group: card, ask to join, then pending", async () => {
    render(<JoinGroupForm initialRef="g_open_climate" fromLink />);
    const card = await screen.findByRole("article", { name: "Open Climate Data Circle" });
    expect(within(card).getByText("7 members")).toBeInTheDocument();
    await userEvent.click(within(card).getByRole("button", { name: /Ask to join/ }));
    expect(await screen.findByRole("status")).toHaveTextContent(/Request sent/);
    expect(await screen.findByText("Request pending")).toBeInTheDocument();
  });
  it("a group I am in links to it", async () => {
    render(<JoinGroupForm initialRef="g_bayes" fromLink />);
    const card = await screen.findByRole("article");
    expect(within(card).getByText("Member")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: /Open/ })).toHaveAttribute("href", "/chats/g_bayes");
  });
  it("a private group I have no state with falls back to the plain form", async () => {
    render(<JoinGroupForm initialRef="0123456789abcdef0123456789abcdef" fromLink />);
    expect(await screen.findByRole("heading", { name: "Ask to join a group" })).toBeInTheDocument();
  });
});

describe("admin: invite links, visibility, bans", () => {
  it("creates a single-use link, copies it and revokes it; no raw group id is shown for a private group (gate 9)", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const create = vi.spyOn(groups, "createLink");
    const { container } = render(<GroupAdminPanel groupId="g_bayes" members={[]} onChange={() => {}} />);
    expect(await screen.findByText("No invite links yet.")).toBeInTheDocument();
    expect(container.textContent).not.toContain("/join/g_bayes");
    await userEvent.click(screen.getByRole("button", { name: "Create link" }));
    expect(create).toHaveBeenCalledWith("g_bayes", { max_uses: 1, expires_in_hours: 168 });
    const list = await screen.findByRole("list", { name: "Invite links" });
    expect(within(list).getByText("Active")).toBeInTheDocument();
    expect(within(list).getByText(/0 of 1 use/)).toBeInTheDocument();
    await userEvent.click(within(list).getByRole("button", { name: "Copy invite link 1" }));
    expect(writeText).toHaveBeenCalledWith(expect.stringMatching(/\/join\/lk\d+\.mocksignature/));
    await userEvent.click(within(list).getByRole("button", { name: "Revoke invite link 1" }));
    expect(await within(await screen.findByRole("list", { name: "Invite links" })).findByText("Revoked")).toBeInTheDocument();
  });

  it("creates a multi-use link with a chosen expiry", async () => {
    const create = vi.spyOn(groups, "createLink");
    render(<GroupAdminPanel groupId="g_bayes" members={[]} onChange={() => {}} />);
    await userEvent.selectOptions(await screen.findByLabelText(/Uses/), "10");
    await userEvent.selectOptions(screen.getByLabelText(/Expires after/), "24");
    await userEvent.click(screen.getByRole("button", { name: "Create link" }));
    expect(create).toHaveBeenCalledWith("g_bayes", { max_uses: 10, expires_in_hours: 24 });
  });

  it("makes the group public and shows the directory link", async () => {
    const upd = vi.spyOn(groups, "update");
    render(<GroupAdminPanel groupId="g_bayes" members={[]} onChange={() => {}} />);
    await userEvent.click(screen.getByRole("radio", { name: /Public/ }));
    expect(upd).toHaveBeenCalledWith("g_bayes", { visibility: "public" });
    expect(await screen.findByText(/now listed in the public directory/)).toBeInTheDocument();
    expect(screen.getByText(/\/join\/g_bayes$/)).toBeInTheDocument();
  });

  it("bans a member and lifts the ban", async () => {
    const ban = vi.spyOn(groups, "ban");
    const changed = vi.fn();
    const members = [{ user_id: "u_lin", display_name: "Xan", role: "member" as const, is_agent: false }];
    render(<GroupBans groupId="g_bayes" members={members} onChange={changed} />);
    await userEvent.selectOptions(screen.getByLabelText("Member"), "u_lin");
    await userEvent.click(screen.getByRole("button", { name: "Ban" }));
    expect(ban).toHaveBeenCalledWith("g_bayes", "u_lin");
    expect(changed).toHaveBeenCalled();
    const list = await screen.findByRole("list", { name: "Banned people" });
    const name = within(list).getByRole("listitem").querySelector("strong")!.textContent!;
    await userEvent.click(within(list).getByRole("button", { name: `Lift ban for ${name}` }));
    expect(await screen.findByText(new RegExp(`Ban lifted for ${name}`))).toBeInTheDocument();
  });
});

describe("membership states", () => {
  it("labels every state in words", () => {
    const { rerender } = render(<MembershipBadge state="pending" />);
    expect(screen.getByText("Request pending")).toBeInTheDocument();
    for (const [s, label] of [["invited", "Invited"], ["member", "Member"], ["removed", "Removed"], ["banned", "Banned"]] as const) {
      rerender(<MembershipBadge state={s} />);
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    rerender(<MembershipBadge state="none" />);
    expect(screen.queryByText("Not a member")).not.toBeInTheDocument();
  });
  it("lists pending, removed and banned groups with what they mean", async () => {
    vi.spyOn(groups, "myMemberships").mockResolvedValue([
      { group_id: "a", group_name: "Alpha", state: "pending" },
      { group_id: "b", group_name: "Beta", state: "removed" },
      { group_id: "c", group_name: "Gamma", state: "banned" },
      { group_id: "d", group_name: "Delta", state: "member" },
    ]);
    render(<MyMembershipStates />);
    expect(await screen.findByRole("link", { name: "Alpha" })).toHaveAttribute("href", "/join/a");
    expect(screen.getByText(/A group admin will answer/)).toBeInTheDocument();
    expect(screen.getByText(/Only an admin can invite you back/)).toBeInTheDocument();
    expect(screen.getByText("Banned")).toBeInTheDocument();
    expect(screen.queryByText("Delta")).not.toBeInTheDocument();
  });
});

describe("public group directory", () => {
  it("lists public groups, filters with a debounce and asks to join", async () => {
    const explore = vi.spyOn(groups, "explore");
    render(<GroupDirectory />);
    const list = await screen.findByRole("list", { name: "Public groups" });
    expect(within(list).getAllByRole("article")).toHaveLength(2);
    await userEvent.type(screen.getByLabelText("Search public groups"), "reef");
    await vi.waitFor(() => expect(explore).toHaveBeenLastCalledWith("reef"));
    expect(explore.mock.calls.filter((c) => c[0] === "r").length).toBe(0); // debounced: not one call per key
    const reef = await screen.findByRole("article", { name: "Reef Ecology Journal Club" });
    await userEvent.click(within(reef).getByRole("button", { name: /Ask to join/ }));
    expect(await screen.findByText("Request pending")).toBeInTheDocument();
  });
  it("says when nothing matches and retries on error", async () => {
    vi.spyOn(groups, "explore").mockRejectedValueOnce(new Error("down"));
    render(<GroupDirectory initialQuery="zzz" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("down");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/No public group matches/)).toBeInTheDocument();
  });
});

describe("search results show membership state", () => {
  it("badges groups and keeps non-members on the join page", () => {
    render(<SearchResultsView onShowType={() => {}} data={{
      query: "lab", type: "groups", counts: { groups: 2 }, unavailable: {},
      results: [
        { type: "groups", id: "g1", title: "Lab One", snippet: "", url: "/join/g1", score: 1, member: false, state: "pending" },
        { type: "groups", id: "g2", title: "Lab Two", snippet: "", url: "/join/g2", score: 0.9, member: false, state: "none" },
      ],
    }} />);
    expect(screen.getByText("Request pending")).toBeInTheDocument();
    expect(screen.getByText("Public group: ask to join")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Lab Two" })).toHaveAttribute("href", "/join/g2");
  });
});
