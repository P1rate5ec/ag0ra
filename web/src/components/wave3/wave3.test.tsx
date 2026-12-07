import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { ideaMarket, tickles } from "@/lib/api/wave3";
import { setMockMode } from "@/lib/api/http";
import { IdeaForm, LegalNotice } from "./IdeaMarket";
import { ProposalCard } from "./Tickles";

function fetchSpy(payload: unknown = {}) {
  const f = vi.fn<(u: string, i?: RequestInit) => Promise<Response>>(async () => new Response(JSON.stringify(payload), { status: 200 }));
  vi.stubGlobal("fetch", f);
  return f;
}

describe("wave3 API wire format", () => {
  beforeEach(() => setMockMode(false));
  afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); });
  it("tickles: list query, vote and reality", async () => {
    const f = fetchSpy({ items: [] });
    await tickles.list({ group_id: "g1", visibility: "public" });
    await tickles.vote("p 1", "yes");
    await tickles.reality("t1", 70);
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/tickles\?group_id=g1&visibility=public$/);
    expect(f.mock.calls[1]![0]).toMatch(/\/v1\/tickles\/proposals\/p%201\/vote$/);
    expect(JSON.parse(String(f.mock.calls[1]![1]!.body))).toEqual({ vote: "yes" });
    expect(JSON.parse(String(f.mock.calls[2]![1]!.body))).toEqual({ score: 70 });
  });
  it("idea market: mine filter, interest and match actions", async () => {
    const f = fetchSpy({ items: [] });
    await ideaMarket.list({ field: "bio", mine: true });
    await ideaMarket.interest("i1", "I can");
    await ideaMarket.sign("m1");
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/ideamarket\/ideas\?field=bio&mine=1$/);
    expect(f.mock.calls[1]![0]).toMatch(/\/ideamarket\/ideas\/i1\/interest$/);
    expect(JSON.parse(String(f.mock.calls[1]![1]!.body))).toEqual({ pitch: "I can" });
    expect(f.mock.calls[2]![0]).toMatch(/\/ideamarket\/matches\/m1\/sign$/);
  });
  it("idea market: existing_work, deal amount, decline, withdraw, score, match get", async () => {
    const f = fetchSpy({});
    await ideaMarket.interest("i1", "I can", "my prior code");
    await ideaMarket.deal("m1", 12000);
    await ideaMarket.decline("m1");
    await ideaMarket.withdraw("i1");
    await ideaMarket.score("i1", { novelty: 4, specificity: 3, feasibility: 5 });
    await ideaMarket.priorArt("i1");
    await ideaMarket.match("m 1");
    const body = (n: number) => JSON.parse(String(f.mock.calls[n]![1]!.body));
    expect(body(0)).toEqual({ pitch: "I can", existing_work: "my prior code" });
    expect(f.mock.calls[1]![0]).toMatch(/\/matches\/m1\/deal$/);
    expect(body(1)).toEqual({ amount_minor: 12000, currency: "USD" });
    expect(f.mock.calls[2]![0]).toMatch(/\/matches\/m1\/decline$/);
    expect(f.mock.calls[3]![0]).toMatch(/\/ideas\/i1\/withdraw$/);
    expect(body(4)).toEqual({ novelty: 4, specificity: 3, feasibility: 5 });
    expect(f.mock.calls[5]![0]).toMatch(/\/ideas\/i1\/prior-art$/);
    expect(f.mock.calls[6]![0]).toMatch(/\/matches\/m%201$/);
  });
});

describe("wave3 rendering", () => {
  it("shows AI label, progress and vote buttons on an open agent proposal", () => {
    render(<ul><ProposalCard p={{ id: "p1", text: "Add a moon base", status: "open", yes: 1, no: 0, by_agent: true }} threshold={3} onVoted={() => {}} /></ul>);
    expect(screen.getByText("AI")).toBeInTheDocument();
    expect(screen.getByText(/1 of 3 yes votes needed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Vote yes" })).toBeInTheDocument();
  });
  it("highlights my vote and shows expiry and close reason", () => {
    render(<ul>
      <ProposalCard p={{ id: "p1", text: "A", status: "open", yes: 1, no: 0, my_vote: "yes", threshold: 2, expires_at: "2030-01-01T00:00:00Z" }} onVoted={() => {}} />
      <ProposalCard p={{ id: "p2", text: "B", status: "rejected", close_reason: "expired", yes: 0, no: 0 }} onVoted={() => {}} />
    </ul>);
    expect(screen.getByRole("button", { name: "You voted yes" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Vote no" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByText(/Closes .* if not accepted/)).toBeInTheDocument();
    expect(screen.getByText(/rejected: Expired after 14 days/)).toBeInTheDocument();
  });
  it("idea form states sealed text, default terms and legal notice", async () => {
    setMockMode(false);
    render(<IdeaForm onDone={() => {}} />);
    expect(screen.getByText(/full text stays sealed/i)).toBeInTheDocument();
    expect(screen.getByText(/5% of net revenue for 5 years/)).toBeInTheDocument();
    expect(screen.getByText(/not legal advice/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Post idea" })).toBeEnabled());
    setMockMode(null);
  });
  it("legal notice text", () => {
    render(<LegalNotice />);
    expect(screen.getByRole("note")).toHaveTextContent("Ideas alone are not legally protectable. This is not legal advice.");
  });
});
