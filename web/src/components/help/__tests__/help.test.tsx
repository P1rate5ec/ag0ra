import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { setMockHealth } from "@/lib/api/mock/support";
import { HELP_ARTICLES, searchArticles } from "@/content/help";
import { blocksText } from "@/content/help/types";
import { itemText, WHATS_NEW } from "@/content/help/whatsNew";
import { setMockFeatures } from "@/lib/api/mock/features";
import WhatsNewPage from "@/app/help/whats-new/page";
import { TERMS } from "@/content/legal/terms";
import { PRIVACY } from "@/content/legal/privacy";
import { RULES } from "@/content/legal/rules";
import { DRAFT_NOTICE, type LegalDoc } from "@/content/legal/types";
import { FEED_ENGINE } from "@/content/legal/licences";
import { LegalFooter } from "../LegalFooter";
import { LegalDocument } from "../LegalDocument";
import { HelpSearch } from "../HelpSearch";
import { StatusBoard } from "../StatusBoard";
import { ContactForm } from "../ContactForm";
import { SupportTicketsSection } from "../SupportTicketsSection";
import { SupportQueue } from "../SupportQueue";
import HelpArticlePage from "@/app/help/[slug]/page";
import TermsPage from "@/app/terms/page";

const auth = vi.hoisted(() => ({ session: null as null | object }));
vi.mock("@/lib/auth/AuthProvider", () => ({ useAuth: () => ({ session: auth.session, ready: true, signInDev: vi.fn(), signOut: vi.fn() }) }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/help", useSearchParams: () => new URLSearchParams(), notFound: () => { throw new Error("NEXT_NOT_FOUND"); } }));
beforeEach(() => { setMockMode(true); resetMock(); auth.session = null; });

const legalText = (d: LegalDoc) => blocksText([...d.intro, ...d.sections.flatMap((s) => s.body)]) + d.sections.map((s) => s.heading).join(" ");
const helpText = () => HELP_ARTICLES.map((a) => `${a.title} ${a.summary} ${a.keywords.join(" ")} ${blocksText(a.body)}`).join(" ")
  + WHATS_NEW.map((e) => `${e.title} ${e.items.map(itemText).join(" ")}`).join(" ");

describe("help content", () => {
  it("has every article the brief lists", () => {
    const titles = HELP_ARTICLES.map((a) => a.title);
    for (const t of ["Getting started", "Account security", "Vault recovery key and trusted contacts", "Safety tools", "Reporting and appeals",
      "Notifications", "Privacy checkup and your data", "Accessibility and language", "Keyboard shortcuts", "Connect your AI", "Contact us",
      "Chat", "The feed", "Groups", "Matching and connect requests", "Your profile and who sees each field"]) {
      expect(titles).toContain(t);
    }
    expect(new Set(HELP_ARTICLES.map((a) => a.slug)).size).toBe(HELP_ARTICLES.length);
  });

  it("never mentions an age and never names the engines", () => {
    const text = helpText();
    expect(text).not.toMatch(/\b(13|18)\b|\bage\b|\bages\b|adult|minor|years old|under-age/i);
    const all = text + legalText(TERMS) + legalText(PRIVACY) + legalText(RULES);
    expect(all).not.toMatch(/zulip|mastodon|keycloak|jitsi/i);
  });

  it("searches titles, keywords and bodies", () => {
    expect(searchArticles("passkey")[0]!.slug).toBe("account-security");
    expect(searchArticles("delete account")[0]!.slug).toBe("privacy-and-your-data");
    expect(searchArticles("muted words")[0]!.slug).toBe("safety-tools");
    expect(searchArticles("zzzz")).toEqual([]);
    expect(searchArticles("")).toHaveLength(HELP_ARTICLES.length);
  });
});

describe("legal drafts", () => {
  it("each starts with the draft notice and highlights placeholders", () => {
    for (const d of [TERMS, PRIVACY, RULES]) {
      const { unmount, container } = render(<LegalDocument doc={d} />);
      const first = container.querySelector("article")!.firstElementChild!;
      expect(first.textContent).toBe(DRAFT_NOTICE);
      unmount();
    }
    const { container } = render(<LegalDocument doc={TERMS} />);
    expect(container.querySelectorAll("mark.tbd").length).toBeGreaterThan(3);
  });

  it("states the agreed terms", () => {
    const t = legalText(TERMS);
    expect(t).toMatch(/at least 13/);
    expect(t).toMatch(/under 18/);
    expect(t).toMatch(/Ontario \[TBD by lawyer/);
    expect(t).toMatch(/hate propaganda as defined in the Criminal Code/i);
    expect(t).toMatch(/misleading advertising/);
    const pv = legalText(PRIVACY);
    expect(pv).toMatch(/do not store your date of birth/);
    expect(pv).toMatch(/zero-data-retention/);
    expect(pv).toMatch(/30-day grace period/);
    expect(pv).toMatch(/Law 25/);
    expect(pv).toMatch(/sub-processors are: \[TBD by lawyer/);
  });

  it("renders the terms page signed out", () => {
    render(<TermsPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Terms of Service" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Help and legal" })).toBeInTheDocument();
  });
});

describe("components", () => {
  it("LegalFooter links to all six pages and the source-code offer", () => {
    render(<LegalFooter />);
    const nav = screen.getByRole("navigation", { name: "Help and legal" });
    expect(within(nav).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["/help", "/contact", "/status", "/terms", "/privacy", "/rules", "/licences"]);
    expect(within(nav).getByRole("link", { name: "Source code" })).toBeInTheDocument();
  });

  it("source page offers the exact feed release and Agora's own files (AGPL, third-pass N20)", async () => {
    const { default: LicencesPage } = await import("@/app/licences/page");
    render(<LicencesPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Source code and licences" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: FEED_ENGINE.upstream })).toHaveAttribute("href", FEED_ENGINE.upstream);
    expect(screen.getByRole("link", { name: /agora-engine\/source\/$/ }).getAttribute("href")).toMatch(/\/agora-engine\/source\/$/);
  });

  it("the source page names the same feed release that is deployed", async () => {
    const fs = await import("node:fs");
    const path = await import("node:path");
    const compose = fs.readFileSync(path.resolve(__dirname, "../../../../../infra/docker-compose.yml"), "utf8");
    expect(compose).toContain(`ghcr.io/mastodon/mastodon:${FEED_ENGINE.version}@`);
    expect(FEED_ENGINE.upstream.endsWith(`/tree/${FEED_ENGINE.version}`)).toBe(true);
  });

  it("HelpSearch filters", async () => {
    setMockFeatures({ vault: "ga" });
    render(<HelpSearch />);
    await userEvent.type(screen.getByLabelText("Search help"), "recovery key");
    expect(await screen.findByRole("link", { name: "Vault recovery key and trusted contacts" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "The feed" })).toBeNull();
  });

  it("lists no article about a switched-off feature at launch", async () => {
    render(<HelpSearch />);
    await screen.findByRole("link", { name: "Getting started" });
    await new Promise((r) => setTimeout(r, 50));
    for (const name of ["Vault recovery key and trusted contacts", "Connect your AI"]) {
      expect(screen.queryByRole("link", { name }), name).toBeNull();
    }
    expect(screen.getByRole("link", { name: "Groups" })).toBeInTheDocument();
  });

  it("an article leaves out the parts about switched-off features, and an off article is not shown", async () => {
    const { unmount } = render(await HelpArticlePage({ params: Promise.resolve({ slug: "chat-and-secure-messages" }) }));
    expect(await screen.findByRole("heading", { level: 1, name: "Chat" })).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 50));
    expect(document.body.textContent).not.toMatch(/secure messages/i);
    unmount();
    render(await HelpArticlePage({ params: Promise.resolve({ slug: "connect-your-ai" }) }));
    expect(await screen.findByRole("heading", { level: 1, name: "Not available yet" })).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/ChatGPT/);
  });

  it("shows those parts once the feature is on", async () => {
    setMockFeatures({ securemsg: "ga", byoagent: "ga" });
    const { unmount } = render(await HelpArticlePage({ params: Promise.resolve({ slug: "chat-and-secure-messages" }) }));
    expect(await screen.findByRole("heading", { name: "Secure messages" })).toBeInTheDocument();
    unmount();
    render(await HelpArticlePage({ params: Promise.resolve({ slug: "connect-your-ai" }) }));
    expect(await screen.findByRole("heading", { level: 1, name: "Connect your AI" })).toBeInTheDocument();
  });

  it("What's new lists no switched-off feature at launch", async () => {
    render(<WhatsNewPage />);
    await screen.findByRole("heading", { name: "Help, safety and account tools" });
    await new Promise((r) => setTimeout(r, 50));
    expect(document.body.textContent).not.toMatch(/vault|secure messages|reputation|surveys|AI assistant/i);
  });

  it("renders an article page and 404s unknown slugs", async () => {
    render(await HelpArticlePage({ params: Promise.resolve({ slug: "keyboard-shortcuts" }) }));
    expect(await screen.findByRole("heading", { level: 1, name: "Keyboard shortcuts" })).toBeInTheDocument();
    await expect(HelpArticlePage({ params: Promise.resolve({ slug: "nope" }) })).rejects.toThrow("NEXT_NOT_FOUND");
  });

  it("StatusBoard shows up and down", async () => {
    const { unmount } = render(<StatusBoard />);
    expect(await screen.findByText("All checked parts of Agora are working.")).toBeInTheDocument();
    unmount();
    setMockHealth({ database: "error: OperationalError" });
    render(<StatusBoard />);
    expect(await screen.findByLabelText("Storage: Having problems")).toBeInTheDocument();
    expect(screen.getByLabelText("Agora service: Working")).toBeInTheDocument();
  });

  it("StatusBoard when the service is unreachable", async () => {
    setMockHealth({ live: false });
    render(<StatusBoard />);
    expect(await screen.findByLabelText("Agora service: Having problems")).toBeInTheDocument();
    expect(screen.getByLabelText("Storage: Not known")).toBeInTheDocument();
  });

  it("ContactForm signed out only offers account help, with an email", async () => {
    render(<ContactForm />);
    expect(screen.queryByLabelText("Topic")).toBeNull();
    await userEvent.type(screen.getByLabelText("Email we can reply to"), "me@example.org");
    await userEvent.type(screen.getByLabelText("Subject"), "Lost my phone");
    await userEvent.type(screen.getByLabelText("What happened?"), "I can't get past two-factor sign-in.");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText(/reply by email/)).toBeInTheDocument();
  });

  it("ContactForm signed in sends a privacy request", async () => {
    auth.session = { kind: "dev", userId: "u_ada" };
    render(<ContactForm />);
    await userEvent.selectOptions(screen.getByLabelText("Topic"), "privacy");
    await userEvent.click(screen.getByLabelText("Delete my personal information"));
    await userEvent.type(screen.getByLabelText("Subject"), "Delete my data");
    await userEvent.type(screen.getByLabelText("What happened?"), "Please delete everything about me.");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText(/follow it under Settings/)).toBeInTheDocument();
  });

  it("SupportTicketsSection lists, opens and replies", async () => {
    render(<SupportTicketsSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Notifications arrive twice" }));
    expect(await screen.findByText(/reloading the page/)).toBeInTheDocument();
    expect(screen.getByText("Waiting on you")).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Add a reply"), "Yes, still happens.");
    await userEvent.click(screen.getByRole("button", { name: "Send reply" }));
    expect(await screen.findByText("Yes, still happens.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("Waiting on Agora")).toBeInTheDocument());
  });

  it("SupportQueue lists privacy requests first and replies", async () => {
    render(<SupportQueue />);
    const cards = await screen.findAllByRole("article");
    expect(cards[0]).toHaveAccessibleName("Ticket Copy of my data");
    await userEvent.click(screen.getByRole("button", { name: "Copy of my data" }));
    await userEvent.type(await screen.findByLabelText("Reply to member"), "Your export is attached.");
    await userEvent.click(screen.getByRole("button", { name: "Send reply" }));
    expect(await screen.findByText("Your export is attached.")).toBeInTheDocument();
  });
});
