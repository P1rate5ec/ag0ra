import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { setMockMode } from "@/lib/api/http";
import { devSession, setSession } from "@/lib/auth/session";
import { takeReturnTo } from "@/lib/auth/returnTo";
import { MeetRedirect, safeTarget } from "@/app/meet/[kind]/[ref]/MeetRedirect";

const SIGNED = "https://meet.agora.example/agora-abc?jwt=SECRET.TOKEN.VALUE";

beforeEach(() => setMockMode(true));
afterEach(() => {
  setMockMode(null);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("/meet/[kind]/[ref]", () => {
  it("redirects to the signed URL without rendering or logging it", async () => {
    setMockMode(false);
    setSession(devSession("u_ada"));
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ url: SIGNED, room: "agora-abc", signed: true,
      expires_in_s: 1200, moderator: false, kind: "interview" }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const logs = [vi.spyOn(console, "log"), vi.spyOn(console, "info"), vi.spyOn(console, "warn"), vi.spyOn(console, "error")];
    const go = vi.fn();
    const { container } = render(<MeetRedirect kind="interview" callRef="iv_1" go={go} />);
    await waitFor(() => expect(go).toHaveBeenCalledWith(SIGNED));
    expect(String((fetchMock.mock.calls[0] as unknown[])[0])).toMatch(/\/v1\/meet\/interview\/iv_1$/);
    expect(container.innerHTML).not.toContain("SECRET");
    for (const l of logs) expect(JSON.stringify(l.mock.calls)).not.toContain("SECRET");
  });

  it("shows a plain message on 404 and does not redirect", async () => {
    setSession(devSession("u_ada"));
    const go = vi.fn();
    render(<MeetRedirect kind="interview" callRef="nope" go={go} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This call link is not available to you");
    expect(go).not.toHaveBeenCalled();
  });

  it("uses the mock route in mock mode", async () => {
    setSession(devSession("u_ada"));
    const go = vi.fn();
    render(<MeetRedirect kind="journalclub" callRef="s1" go={go} />);
    await waitFor(() => expect(go).toHaveBeenCalledWith(`${window.location.origin}/home?meet=journalclub`));
  });

  it("sends a signed-out visitor to sign in and back", async () => {
    const go = vi.fn();
    render(<MeetRedirect kind="skillswap" callRef="sw_1" go={go} />);
    await waitFor(() => expect(go).toHaveBeenCalledWith("/signin"));
    expect(takeReturnTo("/home")).toBe("/meet/skillswap/sw_1");
  });

  it("refuses non-http targets", () => {
    expect(safeTarget("javascript:alert(1)", "https://app.example")).toBeNull();
    expect(safeTarget(SIGNED, "https://app.example")).toBe(SIGNED);
  });
});
