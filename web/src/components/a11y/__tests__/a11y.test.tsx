import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { A11Y_BOOT_SCRIPT, A11Y_KEY, DEFAULT_A11Y, applyA11y, readA11y } from "../prefs";
import { AccessibilitySection } from "../AccessibilitySection";
import { FOCUS_SEARCH_EVENT, Shortcuts, isTyping } from "../Shortcuts";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import SettingsPage from "@/app/(app)/settings/page";
import { AppShell } from "@/components/AppShell";
import { setMockFeatures } from "@/lib/api/mock/features";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { devSession, setSession } from "@/lib/auth/session";
import { LANG_KEY } from "@/lib/i18n";

const push = vi.fn();
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn() }), usePathname: () => "/settings", useSearchParams: () => new URLSearchParams(),
}));

const ATTRS = ["data-text-size", "data-motion", "data-contrast", "data-underline-links", "data-focus-always"];
const root = document.documentElement;
beforeEach(() => { setMockMode(true); resetMock(); push.mockReset(); });
afterEach(() => { ATTRS.forEach((a) => root.removeAttribute(a)); root.lang = "en"; });

describe("accessibility preferences", () => {
  it("reads stored values defensively", () => {
    expect(readA11y(null)).toEqual(DEFAULT_A11Y);
    expect(readA11y("not json")).toEqual(DEFAULT_A11Y);
    expect(readA11y(JSON.stringify({ textSize: "huge", motion: "reduce", contrast: "yes", altReminder: false })))
      .toEqual({ ...DEFAULT_A11Y, motion: "reduce", altReminder: false });
    expect(DEFAULT_A11Y.altReminder).toBe(true);
    expect(DEFAULT_A11Y.motion).toBe("system");
  });

  it("applies and clears <html> attributes", () => {
    applyA11y({ textSize: "larger", motion: "reduce", contrast: true, underlineLinks: true, focusAlways: true, altReminder: true });
    expect(root.getAttribute("data-text-size")).toBe("larger");
    expect(root.getAttribute("data-motion")).toBe("reduce");
    expect(root.getAttribute("data-contrast")).toBe("more");
    expect(root.getAttribute("data-underline-links")).toBe("on");
    expect(root.getAttribute("data-focus-always")).toBe("on");
    applyA11y(DEFAULT_A11Y);
    ATTRS.forEach((a) => expect(root.hasAttribute(a)).toBe(false));
  });

  it("the before-paint script applies the same attributes as applyA11y", () => {
    window.localStorage.setItem(A11Y_KEY, JSON.stringify({ textSize: "largest", motion: "allow", contrast: true, underlineLinks: false, focusAlways: true }));
    new Function(A11Y_BOOT_SCRIPT)();
    expect(root.getAttribute("data-text-size")).toBe("largest");
    expect(root.getAttribute("data-motion")).toBe("allow");
    expect(root.getAttribute("data-contrast")).toBe("more");
    expect(root.hasAttribute("data-underline-links")).toBe(false);
    expect(root.getAttribute("data-focus-always")).toBe("on");
  });

  it("the settings card saves each choice and applies it at once", async () => {
    const user = userEvent.setup();
    render(<AccessibilitySection />);
    const card = screen.getByRole("region", { name: "Accessibility" });
    expect(card).toHaveAttribute("id", "accessibility");
    await user.click(screen.getByLabelText("Larger"));
    await user.selectOptions(screen.getByLabelText("Motion"), "reduce");
    await user.click(screen.getByLabelText("Higher contrast"));
    await user.click(screen.getByLabelText("Underline links"));
    await user.click(screen.getByLabelText(/Always show focus outlines/));
    expect(screen.getByLabelText(/Remind me to add image descriptions/)).toBeChecked();
    await user.click(screen.getByLabelText(/Remind me to add image descriptions/));
    expect(root.getAttribute("data-text-size")).toBe("larger");
    expect(root.getAttribute("data-motion")).toBe("reduce");
    expect(root.getAttribute("data-contrast")).toBe("more");
    expect(root.getAttribute("data-underline-links")).toBe("on");
    expect(root.getAttribute("data-focus-always")).toBe("on");
    expect(JSON.parse(window.localStorage.getItem(A11Y_KEY)!)).toMatchObject({ textSize: "larger", altReminder: false });
    await user.click(screen.getByRole("button", { name: "Reset to defaults" }));
    ATTRS.forEach((a) => expect(root.hasAttribute(a)).toBe(false));
    expect(screen.getByLabelText("Default")).toBeChecked();
  });
});

describe("keyboard shortcuts", () => {
  it("knows which targets are text entry", () => {
    const make = (html: string) => { const d = document.createElement("div"); d.innerHTML = html; document.body.append(d); return d.firstElementChild!; };
    expect(isTyping(make('<input type="text">'))).toBe(true);
    expect(isTyping(make("<textarea></textarea>"))).toBe(true);
    expect(isTyping(make('<input type="checkbox">'))).toBe(false);
    expect(isTyping(make("<button>x</button>"))).toBe(false);
    expect(isTyping(document.body)).toBe(false);
  });

  it("'/' asks the search box to focus, 'g' chords navigate", () => {
    render(<Shortcuts />);
    const onSearch = vi.fn();
    window.addEventListener(FOCUS_SEARCH_EVENT, onSearch);
    fireEvent.keyDown(document.body, { key: "/" });
    expect(onSearch).toHaveBeenCalledTimes(1);
    window.removeEventListener(FOCUS_SEARCH_EVENT, onSearch);
    for (const [k, href] of [["h", "/home"], ["n", "/notifications"], ["s", "/settings"], ["c", "/chats"]]) {
      fireEvent.keyDown(document.body, { key: "g" });
      fireEvent.keyDown(document.body, { key: k });
      expect(push).toHaveBeenLastCalledWith(href);
    }
    fireEvent.keyDown(document.body, { key: "h" }); // no "g" first
    expect(push).toHaveBeenCalledTimes(4);
  });

  it("does nothing while typing in a field or with modifier keys", () => {
    render(<><Shortcuts /><input aria-label="Note" /><textarea aria-label="Body" /></>);
    const onSearch = vi.fn();
    window.addEventListener(FOCUS_SEARCH_EVENT, onSearch);
    const input = screen.getByLabelText("Note");
    fireEvent.keyDown(input, { key: "/" });
    fireEvent.keyDown(input, { key: "?" });
    fireEvent.keyDown(input, { key: "g" });
    fireEvent.keyDown(input, { key: "h" });
    fireEvent.keyDown(screen.getByLabelText("Body"), { key: "/" });
    fireEvent.keyDown(document.body, { key: "/", ctrlKey: true });
    expect(onSearch).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    window.removeEventListener(FOCUS_SEARCH_EVENT, onSearch);
  });

  it("'?' opens an in-page dialog that takes focus and gives it back on Escape", () => {
    render(<><button>Before</button><Shortcuts /></>);
    const before = screen.getByRole("button", { name: "Before" });
    before.focus();
    fireEvent.keyDown(before, { key: "?" });
    const dialog = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(within(dialog).getByText("Go to Notifications")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Close" })).toHaveFocus();
    fireEvent.keyDown(document.body, { key: "g" }); // shortcuts pause while the list is open
    fireEvent.keyDown(document.body, { key: "h" });
    expect(push).not.toHaveBeenCalled();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(before).toHaveFocus();
  });
});

describe("settings and shell", () => {
  it("settings still renders every section, with language and accessibility cards", async () => {
    setSession(devSession("u_ada"));
    setMockFeatures({ agents: "labs", vault: "labs", seal: "labs", reputation: "beta" }); // the AI card needs agents
    render(<AuthProvider><SettingsPage /></AuthProvider>);
    expect(await screen.findByRole("heading", { name: "Privacy and visibility" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "AI" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Notifications" })).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Your data" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Language" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Accessibility" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete my account now" })).toBeDisabled();
  });

  it("settings in French, with the localized confirm word for deletion", async () => {
    window.localStorage.setItem(LANG_KEY, "fr");
    const user = userEvent.setup();
    setSession(devSession("u_ada"));
    render(<AuthProvider><SettingsPage /></AuthProvider>);
    expect(await screen.findByRole("heading", { name: "Confidentialité et visibilité" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Accessibilité" })).toBeInTheDocument();
    await user.type(await screen.findByLabelText(/tapez SUPPRIMER/), "SUPPRIMER");
    expect(screen.getByRole("button", { name: "Supprimer mon compte maintenant" })).toBeEnabled();
  });

  it("the shell has a skip link, opens the shortcuts list from a button, and translates its nav", async () => {
    setSession(devSession("u_ada"));
    const user = userEvent.setup();
    const { unmount } = render(<AuthProvider><AppShell><p>content</p></AppShell></AuthProvider>);
    await screen.findByText("content");
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveAttribute("href", "#main");
    await user.click(screen.getByRole("button", { name: "Keyboard shortcuts" }));
    expect(screen.getByRole("dialog", { name: "Keyboard shortcuts" })).toBeInTheDocument();
    unmount();
    act(() => window.localStorage.setItem(LANG_KEY, "fr"));
    render(<AuthProvider><AppShell><p>contenu</p></AppShell></AuthProvider>);
    await screen.findByText("contenu");
    expect(screen.getByRole("link", { name: "Paramètres" })).toHaveAttribute("href", "/settings");
    // The Chats item may carry its unread badge ("… 3 non lues"), part of its accessible name.
    expect(screen.getByRole("link", { name: /^Clavardage et groupes/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Se déconnecter" })).toBeInTheDocument();
  });
});
