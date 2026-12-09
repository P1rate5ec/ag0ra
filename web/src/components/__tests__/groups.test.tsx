import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { GroupAdminPanel, GroupInvitations, JoinGroupForm } from "../GroupMembership";
import { groups, requests } from "@/lib/api";
import { search } from "@/lib/api/search";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";

beforeEach(() => { setMockMode(true); resetMock(); });
afterEach(() => { setMockMode(null); vi.restoreAllMocks(); });

describe("group membership", () => {
  it("accepts an invitation", async () => {
    vi.spyOn(groups, "invites").mockResolvedValue([{ id: "i1", group_id: "g9", group_name: "Soil lab", invited_by: "u_bea" }]);
    const accept = vi.spyOn(groups, "acceptInvite").mockResolvedValue({ status: "accepted", group_id: "g9" });
    const joined = vi.fn();
    render(<GroupInvitations onJoined={joined} />);
    await userEvent.click(await screen.findByRole("button", { name: /Accept.*Soil lab/ }));
    expect(accept).toHaveBeenCalledWith("i1");
    await vi.waitFor(() => expect(joined).toHaveBeenCalled());
  });
  it("asks to join by group id", async () => {
    const join = vi.spyOn(groups, "requestJoin");
    render(<JoinGroupForm />);
    // The old path: a typed id the groups search does not know is still sent as an id.
    await userEvent.type(screen.getByLabelText("Invite link or group name"), "g42");
    await userEvent.click(screen.getByRole("button", { name: "Find group" }));
    await vi.waitFor(() => expect(join).toHaveBeenCalledWith("g42", ""));
    expect(await screen.findByRole("status")).toHaveTextContent(/Request sent/);
  });
  it("asks to join from a pasted invite link without a search (Kimi M10)", async () => {
    const join = vi.spyOn(groups, "requestJoin");
    const find = vi.spyOn(search, "query");
    render(<JoinGroupForm />);
    await userEvent.type(screen.getByLabelText("Invite link or group name"), "https://agora.example/join/0123456789abcdef0123456789abcdef");
    await userEvent.click(screen.getByRole("button", { name: "Ask to join" }));
    expect(join).toHaveBeenCalledWith("0123456789abcdef0123456789abcdef", "");
    expect(find).not.toHaveBeenCalled();
  });
  it("finds a group by name and asks to join it (Kimi M10)", async () => {
    const join = vi.spyOn(groups, "requestJoin");
    render(<JoinGroupForm />);
    await userEvent.type(screen.getByLabelText("Invite link or group name"), "climate data");
    await userEvent.click(screen.getByRole("button", { name: "Find group" }));
    const list = await screen.findByRole("list", { name: "Groups found" });
    await userEvent.click(within(list).getByRole("button", { name: /Ask to join Open Climate Data Circle/ }));
    expect(join).toHaveBeenCalledWith("g_open_climate", "");
    expect(await screen.findByRole("status")).toHaveTextContent(/Request sent/);
  });
  it("says so when no group matches a name", async () => {
    vi.spyOn(search, "query").mockResolvedValue({ query: "x", type: "groups", results: [], counts: {}, unavailable: {} });
    const join = vi.spyOn(groups, "requestJoin");
    render(<JoinGroupForm />);
    await userEvent.type(screen.getByLabelText("Invite link or group name"), "no such circle");
    await userEvent.click(screen.getByRole("button", { name: "Find group" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/No group found/);
    expect(join).not.toHaveBeenCalled();
  });
  it("an invite link to a group I am in shows Open instead of a request", async () => {
    vi.spyOn(groups, "preview").mockResolvedValue({ id: "g_bayes", name: "Bayesian Methods Reading Group", description: "",
      kind: "study", member_count: 4, visibility: "private", my_state: "member" });
    render(<JoinGroupForm initialRef="g_bayes" fromLink />);
    expect(await screen.findByRole("link", { name: /Open/ })).toHaveAttribute("href", "/chats/g_bayes");
  });
  it("an invite link to a group I am not in offers the request", async () => {
    vi.spyOn(groups, "preview").mockRejectedValue(new Error("not found"));
    const join = vi.spyOn(groups, "requestJoin");
    render(<JoinGroupForm initialRef="0123456789abcdef0123456789abcdef" fromLink />);
    await userEvent.click(await screen.findByRole("button", { name: "Ask to join" }));
    expect(join).toHaveBeenCalledWith("0123456789abcdef0123456789abcdef", "");
  });
  it("shows admins signed invite links, not a raw id (private group; plan Phase 2 item 5)", async () => {
    vi.spyOn(requests, "connections").mockResolvedValue([]);
    const { container } = render(<GroupAdminPanel groupId="g1" members={[]} onChange={() => {}} />);
    expect(screen.getByRole("button", { name: "Create link" })).toBeInTheDocument();
    expect(container.textContent).not.toContain("/join/g1");
  });
  it("lets an admin invite a connection and approve a join request", async () => {
    vi.spyOn(requests, "connections").mockResolvedValue([{ user_id: "u_bea", display_name: "Bea" } as never]);
    vi.spyOn(groups, "joinRequests").mockResolvedValue([{ id: "r1", user_id: "u_cy", display_name: "Cy", note: "hi", created_at: "" }]);
    const invite = vi.spyOn(groups, "invite").mockResolvedValue({});
    const decide = vi.spyOn(groups, "decideJoin").mockResolvedValue({});
    render(<GroupAdminPanel groupId="g1" members={[]} onChange={() => {}} />);
    await screen.findByRole("option", { name: "Bea" });
    await userEvent.selectOptions(screen.getByLabelText("Connection to invite"), "u_bea");
    await userEvent.click(screen.getByRole("button", { name: "Invite" }));
    expect(invite).toHaveBeenCalledWith("g1", "u_bea");
    await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
    expect(decide).toHaveBeenCalledWith("g1", "r1", true);
  });
});
