import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { GroupAdminPanel, GroupInvitations, JoinGroupForm } from "../GroupMembership";
import { groups, requests } from "@/lib/api";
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
    await userEvent.type(screen.getByLabelText("Group id"), "g42");
    await userEvent.click(screen.getByRole("button", { name: "Ask to join" }));
    expect(join).toHaveBeenCalledWith("g42", "");
    expect(await screen.findByRole("status")).toHaveTextContent(/Request sent/);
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
