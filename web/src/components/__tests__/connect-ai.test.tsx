import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { Consent } from "../ConnectAiConsent";
import ConnectAiPage from "@/app/(app)/connect-ai/page";
import { saveReturnTo, takeReturnTo } from "@/lib/auth/returnTo";
import type { ConsentRequest } from "@/lib/api/byoagent";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));

beforeEach(() => { setMockMode(true); window.sessionStorage.clear(); });

const req: ConsentRequest = {
  request_id: "r1", client_name: "Claude", client_id: "cli_1", client_kind: "dcr", client_host: null, redirect_host: "claude.ai",
  loopback: false, expires_at: "2026-12-06T04:00:00Z",
  scopes: [{ scope: "people.search", text: "Search public profiles to find people for you" }],
  optional_scopes: [{ scope: "groups.post", text: "Post AI-labelled messages in groups that allow AI to post" }],
};

describe("Connect your AI consent", () => {
  it("shows the app, where it returns to, defaults, and redirects on allow", async () => {
    const go = vi.fn();
    render(<Consent req={req} go={go} />);
    // a self-registered app is always marked unverified (audit N17), and its app id is shown
    expect(screen.getByRole("heading")).toHaveTextContent("Connect Claude unverified app to Agora?");
    expect(screen.getByText("cli_1")).toBeInTheDocument();
    expect(screen.getByText("claude.ai")).toBeInTheDocument();
    expect(screen.getByLabelText("Search public profiles to find people for you")).toBeChecked();
    expect(screen.getByLabelText(/Post AI-labelled messages/)).not.toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    await waitFor(() => expect(go).toHaveBeenCalledWith("about:blank#approved"));
  });

  it("warns for apps on the member's own computer and can cancel", async () => {
    const go = vi.fn();
    render(<Consent req={{ ...req, loopback: true, redirect_host: "localhost" }} go={go} />);
    expect(screen.getByRole("alert")).toHaveTextContent("runs on your own computer");
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(go).toHaveBeenCalledWith("about:blank#denied"));
  });

  it("shows server warnings and the verified domain of a metadata-document app (audit N17)", () => {
    render(<Consent req={{ ...req, client_kind: "cimd", client_host: "claude.ai", verified: true,
      warnings: [{ code: "redirect_mismatch", text: "After you choose you go to evil.example, not to claude.ai" }] }} go={vi.fn()} />);
    expect(screen.getByRole("heading")).toHaveTextContent("Connect Claude to Agora?");
    expect(screen.getByRole("alert")).toHaveTextContent("evil.example, not to claude.ai");
    expect(screen.getAllByText("claude.ai", { selector: "strong" })).toHaveLength(2); // returns to + identified by
    expect(screen.queryByText("unverified app")).not.toBeInTheDocument();
  });

  it("cannot allow with no permissions chosen", async () => {
    render(<Consent req={req} go={vi.fn()} />);
    await userEvent.click(screen.getByLabelText("Search public profiles to find people for you"));
    expect(screen.getByRole("button", { name: "Allow" })).toBeDisabled();
  });
});

describe("Connect your AI page", () => {
  it("shows the link, per-app steps, connections and free usage", async () => {
    render(<ConnectAiPage />);
    expect(await screen.findByDisplayValue("https://api.agora.example/mcp")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Claude Code" }));
    expect(screen.getByDisplayValue("claude mcp add --transport http agora https://api.agora.example/mcp")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Disconnect" })).toBeInTheDocument();
    expect(screen.getByText(/Free plan: up to 2,000 calls a day/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Disconnect" })).not.toBeInTheDocument());
  });
});

describe("returnTo", () => {
  it("keeps same-site paths only, once", () => {
    saveReturnTo("/connect-ai/authorize?request=r1");
    expect(takeReturnTo("/home")).toBe("/connect-ai/authorize?request=r1");
    expect(takeReturnTo("/home")).toBe("/home");
    saveReturnTo("//evil.example");
    expect(takeReturnTo("/home")).toBe("/home");
  });
});
