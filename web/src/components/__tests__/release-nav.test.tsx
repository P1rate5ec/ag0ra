/** Navigation from GET /v1/features (Kimi Phase 2 items 7 and 10; third-pass N3). */
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { LAUNCH_CORE, setMockFeatures } from "@/lib/api/mock/features";
import { featuresApi } from "@/lib/api/features";
import { AppShell } from "../AppShell";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { setSession, devSession } from "@/lib/auth/session";
import { isEnabled, moduleForPath, releaseLabel } from "@/lib/release";
import { PRIMARY_NAV } from "@/lib/nav";

let path = "/home";
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => path, useSearchParams: () => new URLSearchParams() }));

beforeEach(() => { setMockMode(true); resetMock(); path = "/home"; setSession(devSession("u_ada")); });

const shell = () => render(<AuthProvider><AppShell><p>screen content</p></AppShell></AuthProvider>);

describe("release-driven navigation", () => {
  it("the mock serves /v1/features with the launch core only", async () => {
    const f = await featuresApi.get();
    expect(Object.keys(f.modules).sort()).toEqual([...LAUNCH_CORE].sort());
    expect(f.modules.vault).toBeUndefined();
  });

  it("five primary workflows; non-core destinations and tools are not linked at launch", async () => {
    shell();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    await within(nav).findByRole("link", { name: "Governance" }); // core tool (governance, non-money)
    expect(PRIMARY_NAV.map((n) => n.href)).toEqual(["/home", "/discover", "/requests", "/chats", "/notifications"]);
    for (const name of ["Idea Vault", "Secure messages", "Surveys & polls", "Startups & business", "Reputation",
      "Connect your AI", "Escrow deals", "Wallet and split plans", "Missing Piece", "Paper Rooms"]) {
      expect(within(nav).queryByRole("link", { name: new RegExp(name) }), name).toBeNull();
    }
    expect(within(nav).getByRole("link", { name: "Profile" })).toHaveAttribute("href", "/profile");
  });

  it("screens outside the navigation still get a phone title", async () => {
    path = "/search";
    const { container, unmount } = shell();
    await screen.findByRole("navigation", { name: "Main" });
    expect(container.querySelector(".mobile-title")).toHaveTextContent(/^Search$/);
    unmount();
    path = "/join/g1";
    const again = shell();
    await screen.findByRole("navigation", { name: "Main" });
    expect(again.container.querySelector(".mobile-title")).toHaveTextContent(/^Join a group$/);
  });

  it("enabled long-tail tools appear with their release-state label", async () => {
    setMockFeatures({ seal: "labs", vault: "labs", surveys: "beta", missingpiece: "alpha" });
    shell();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const vault = await within(nav).findByRole("link", { name: /Idea Vault/ });
    expect(within(vault).getByText("Labs")).toBeInTheDocument();
    expect(within(within(nav).getByRole("link", { name: /Surveys/ })).getByText("Beta")).toBeInTheDocument();
    expect(within(within(nav).getByRole("link", { name: /^Missing Piece/ })).getByText("Alpha")).toBeInTheDocument();
    expect(within(within(nav).getByRole("link", { name: /Governance/ })).queryByText(/Labs|Alpha|Beta/)).toBeNull();
  });

  it("a non-core screen visited directly shows 'not available yet'", async () => {
    path = "/vault";
    shell();
    expect(await screen.findByRole("heading", { name: "Not available yet" })).toBeInTheDocument();
    expect(screen.queryByText("screen content")).toBeNull();
  });

  it("the same screen renders once the member's cohort has it", async () => {
    setMockFeatures({ seal: "labs", vault: "labs" });
    path = "/vault/some-entry";
    shell();
    expect(await screen.findByText("screen content")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Not available yet" })).toBeNull();
  });

  it("core screens never wait on the feature list", async () => {
    path = "/requests";
    shell();
    expect(await screen.findByText("screen content")).toBeInTheDocument();
  });
});

describe("release helpers", () => {
  it("maps paths to modules", () => {
    expect(moduleForPath("/vault")).toBe("vault");
    expect(moduleForPath("/secure/abc")).toBe("securemsg");
    expect(moduleForPath("/connect-ai")).toBe("byoagent");
    expect(moduleForPath("/missing-piece")).toBe("missingpiece");
    expect(moduleForPath("/governance")).toBe("governance");
    expect(moduleForPath("/home")).toBeUndefined();
    expect(moduleForPath("/chats/g1")).toBeUndefined();
  });
  it("labels and enablement", () => {
    expect(releaseLabel("labs")).toBe("Labs");
    expect(releaseLabel("ga")).toBeNull();
    expect(releaseLabel("core")).toBeNull();
    expect(isEnabled(undefined, "vault")).toBe(false);
    expect(isEnabled(undefined, undefined)).toBe(true);
    expect(isEnabled({ modules: { vault: "labs" }, staff: false }, "vault")).toBe(true);
  });
});
