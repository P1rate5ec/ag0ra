import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { mockDb, resetMock } from "@/lib/api/mock/router";
import { enableBrowserPush, notifyPrefs, remaining, urlBase64ToBytes } from "@/lib/api/notifyprefs";
import { NotificationExtrasSection } from "../NotificationControls";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/settings", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { setMockMode(true); resetMock(); });

describe("notifyprefs helpers", () => {
  it("formats remaining pause time and decodes VAPID keys", () => {
    const now = Date.parse("2026-12-07T10:00:00Z");
    expect(remaining("2026-12-07T13:20:00Z", now)).toBe("3 h 20 min");
    expect(remaining("2026-12-07T10:05:00Z", now)).toBe("5 min");
    expect(remaining("2026-12-07T09:00:00Z", now)).toBeNull();
    expect(remaining(null, now)).toBeNull();
    expect(Array.from(urlBase64ToBytes("AP8"))).toEqual([0, 255]);
  });

  it("subscribes and unsubscribes a browser in mock mode", async () => {
    await notifyPrefs.subscribeWeb({ endpoint: "https://fcm.googleapis.com/fcm/send/x", keys: { p256dh: "p", auth: "a" } });
    expect((await notifyPrefs.controls()).webpush.subscriptions).toBe(1);
    expect(await notifyPrefs.unsubscribeWeb("https://fcm.googleapis.com/fcm/send/x")).toEqual({ removed: true });
  });

  it("does not ask for permission when the browser cannot do push", async () => {
    const r = await enableBrowserPush();
    expect(r.ok).toBe(false);
  });
});

describe("NotificationExtrasSection", () => {
  it("renders the card with e-mail in use and pauses then resumes", async () => {
    const { container } = render(<NotificationExtrasSection />);
    expect(container.querySelector("section#notification-extras.card")).not.toBeNull();
    expect(await screen.findByText(mockDb().me.email!)).toBeInTheDocument();
    expect(screen.getByText(/Daily digest is on for 1 kind/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Pause for"), "8h");
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(await screen.findByText(/paused for (8 h|7 h 59 min) more/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Turn notifications back on" }));
    expect(await screen.findByText("Notifications are back on.")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Pause for"), "forever");
    await userEvent.click(screen.getByRole("button", { name: "Pause" }));
    expect(await screen.findByText(/paused until you turn them back on/)).toBeInTheDocument();
  });

  it("saves quiet hours with a time zone", async () => {
    render(<NotificationExtrasSection />);
    await userEvent.click(await screen.findByLabelText("Use quiet hours"));
    const start = screen.getByLabelText("From");
    await userEvent.clear(start);
    await userEvent.type(start, "21:30");
    await userEvent.click(screen.getByRole("button", { name: "Save quiet hours" }));
    expect(await screen.findByText(/Quiet from 21:30 to 07:00/)).toBeInTheDocument();
    expect(mockDb().prefs.quiet_start).toBe("21:30");
    expect(mockDb().prefs.timezone).toBe("Europe/Zurich");
  });

  it("stops e-mail digests, sends a test, and asks nothing before the click", async () => {
    const perm = vi.fn();
    vi.stubGlobal("Notification", Object.assign(function N() {}, { requestPermission: perm }));
    render(<NotificationExtrasSection />);
    await userEvent.click(await screen.findByRole("button", { name: "Stop all e-mail digests" }));
    expect(await screen.findByText("You unsubscribed from e-mail digests.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Send a test notification" }));
    expect(await screen.findByText(/No browser or phone is set up/)).toBeInTheDocument();
    expect(perm).not.toHaveBeenCalled();
    const block = screen.getByRole("group", { name: "Browser and devices" });
    expect(within(block).getByRole("button", { name: "Turn on browser notifications" })).toBeEnabled();
    vi.unstubAllGlobals();
  });
});
