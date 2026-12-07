import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { anomaly, feedLink } from "@/lib/api";
import { ideaMarket, type IdeaMatch } from "@/lib/api/wave3";
import { FeedLinkCard } from "../FeedLink";
import { AnomalyMatches } from "../AnomalyMatches";
import { MatchRow } from "../wave3/IdeaMarket";
import Index from "@/app/page";

function fetchSpy(payload: unknown = {}) {
  const f = vi.fn<(u: string, i?: RequestInit) => Promise<Response>>(async () => new Response(JSON.stringify(payload), { status: 200 }));
  vi.stubGlobal("fetch", f);
  return f;
}

describe("wire format", () => {
  beforeEach(() => setMockMode(false));
  afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); });
  it("feed link status and start", async () => {
    const f = fetchSpy({ linked: false, account_id: null, status: "not_linked" });
    await feedLink.status();
    await feedLink.start();
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/account\/feed\/link$/);
    expect(f.mock.calls[1]![1]!.method).toBe("POST");
  });
  it("anomaly connect uses connect-data then sends the connect request", async () => {
    const f = vi.fn<(u: string, i?: RequestInit) => Promise<Response>>(async (u) => new Response(JSON.stringify(
      String(u).includes("connect-data") ? { connect_request: { to_user_id: "u_9", message: "hi" } }
        : { id: "r1", from_user_id: "u_1", to_user_id: "u_9", note: "hi", status: "pending", created_at: "" }), { status: 200 }));
    vi.stubGlobal("fetch", f);
    await anomaly.connect("am 1");
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/anomaly\/matches\/am%201\/connect-data$/);
    expect(f.mock.calls[0]![1]!.method).toBe("POST");
    expect(JSON.parse(String(f.mock.calls[1]![1]!.body))).toEqual({ to_user_id: "u_9", note: "hi" });
  });
  it("idea market overlap", async () => {
    const f = fetchSpy({});
    await ideaMarket.overlap("m1", "my work");
    expect(f.mock.calls[0]![0]).toMatch(/\/ideamarket\/matches\/m1\/overlap$/);
    expect(JSON.parse(String(f.mock.calls[0]![1]!.body))).toEqual({ existing_work: "my work" });
  });
});

describe("Connect your feed", () => {
  beforeEach(() => { setMockMode(true); resetMock(); });
  it("shows status, starts the link and navigates to the returned address", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const user = userEvent.setup();
    render(<FeedLinkCard />);
    expect(await screen.findByText("Status: not connected yet.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Connect your feed" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/?feed=linked"));
    vi.unstubAllGlobals();
  });
  it("shows the result of the callback in plain words", async () => {
    render(<FeedLinkCard result={{ feed: "error", reason: "account_mismatch" }} />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/different e-mail/);
    expect(document.body.textContent).not.toMatch(/mastodon|zulip/i);
  });
  it("shows connected after a successful link", async () => {
    await feedLink.start();
    render(<FeedLinkCard result={{ feed: "linked" }} />);
    expect(await screen.findByText("Your feed is connected.")).toBeInTheDocument();
    expect(await screen.findByText("Status: connected.")).toBeInTheDocument();
  });
  it("root page forwards ?feed= to settings", async () => {
    const replace = vi.fn();
    vi.stubGlobal("location", { ...window.location, search: "?feed=error&reason=denied", replace });
    render(<Index />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/settings?feed=error&reason=denied"));
    vi.unstubAllGlobals();
  });
});

describe("Anomaly matches", () => {
  beforeEach(() => { setMockMode(true); resetMock(); });
  it("consent, then connect request without showing a user id", async () => {
    const user = userEvent.setup();
    render(<AnomalyMatches />);
    await user.click(await screen.findByRole("button", { name: "Yes, introduce us" }));
    await user.click(await screen.findByRole("button", { name: "Send a connect request" }));
    expect(await screen.findByText("Connect request sent.")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/u_grace/);
  });
});

describe("Idea Market overlap button", () => {
  beforeEach(() => { setMockMode(true); resetMock(); });
  const base = { id: "m1", status: "accepted", role: "builder", pitch: "p", owner_signed: true, builder_signed: false, overlap_check: "skipped" } as unknown as IdeaMatch;
  it("is disabled until both sides signed", () => {
    render(<ul><MatchRow m={base} onChange={() => {}} /></ul>);
    expect(screen.getByRole("button", { name: "Run overlap check" })).toBeDisabled();
  });
  it("is hidden for the originator", () => {
    render(<ul><MatchRow m={{ ...base, role: "owner", status: "signed" }} onChange={() => {}} /></ul>);
    expect(screen.queryByRole("button", { name: "Run overlap check" })).toBeNull();
  });
  it("calls the overlap route once signed", async () => {
    const f = fetchSpy({ ...base, status: "signed", overlap_check: "done", overlap: "No overlap" });
    setMockMode(false);
    const user = userEvent.setup();
    render(<ul><MatchRow m={{ ...base, status: "signed" }} onChange={() => {}} /></ul>);
    await user.type(screen.getByLabelText("Your existing related work"), "my notes");
    await user.click(screen.getByRole("button", { name: "Run overlap check" }));
    await waitFor(() => expect(f.mock.calls[0]![0]).toMatch(/\/matches\/m1\/overlap$/));
    expect(await screen.findByText("Overlap check: done.")).toBeInTheDocument();
    vi.unstubAllGlobals();
    setMockMode(null);
  });
});
