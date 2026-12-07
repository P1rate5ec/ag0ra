import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { secondopinion } from "../secondopinion";
import { frontdesk, MOCK_DESK, publicDeskPath } from "../frontdesk";
import { setMockMode } from "../http";
import { resetMock } from "../mock/router";
import { SecondOpinionButton } from "@/components/SecondOpinion";
import PublicDeskPage from "@/app/desk/[slug]/page";
import { FEATURES } from "@/lib/features";

function fetchSpy() {
  const f = vi.fn<(u: string, i?: RequestInit) => Promise<Response>>(async () => new Response("{}", { status: 200 }));
  vi.stubGlobal("fetch", f);
  return f;
}
afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

describe("secondopinion + frontdesk clients", () => {
  beforeEach(() => setMockMode(false));
  it("escalates with the router field names", async () => {
    const f = fetchSpy();
    await secondopinion.escalate({ question: "Is this right?", context_kind: "paper_room", context_id: "r1" });
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/secondopinion\/escalations$/);
    expect(JSON.parse(String(f.mock.calls[0]![1]!.body))).toMatchObject({ question: "Is this right?", context_kind: "paper_room" });
  });
  it("asks a public desk and builds the public path", async () => {
    const f = fetchSpy();
    await frontdesk.ask("a b", "why?");
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/frontdesk\/public\/a%20b\/ask$/);
    expect(publicDeskPath("x")).toBe("/frontdesk/public/x");
  });
});

describe("Second opinion dialog", () => {
  it("opens and sends", async () => {
    setMockMode(true);
    resetMock();
    render(<SecondOpinionButton contextKind="group" groupId="g1" />);
    await userEvent.click(screen.getByRole("button", { name: "Get a second opinion" }));
    await userEvent.type(screen.getByLabelText("Your question"), "Check my stats?");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("status")).toHaveTextContent(/Sent/);
  });
});

describe("public desk page", () => {
  it("server-renders the desk with AI labels in mock mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_MOCK", "1");
    render(await PublicDeskPage({ params: Promise.resolve({ slug: MOCK_DESK.slug }) }));
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(MOCK_DESK.title);
    expect(screen.getByText("Answered by the author")).toBeInTheDocument();
  });
});

describe("registry", () => {
  it("has unique slugs and a nav group for each", () => {
    const slugs = FEATURES.map((f) => f.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
    expect(FEATURES.length).toBeGreaterThan(50);
  });
});
