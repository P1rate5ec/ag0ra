import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { resetMock } from "@/lib/api/mock/router";
import { mockSecureServer, resetSecuremsg } from "@/lib/api/mock/securemsg";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { devSession, setSession } from "@/lib/auth/session";
import { SecureDevice } from "@/lib/securemsg/client";
import * as localStore from "@/lib/securemsg/localStore";
import { memoryStore } from "@/lib/securemsg/localStore";
import { DeviceSetup } from "../securemsg/DeviceSetup";
import { expiryText } from "../securemsg/SecureInbox";
import SecureMessagesPage from "@/app/(app)/secure/page";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/secure", useSearchParams: () => new URLSearchParams() }));
beforeEach(() => { vi.restoreAllMocks(); setMockMode(true); resetMock(); });

const CFG = { suites: ["openpgp" as const], default_suite: "openpgp" as const, pq_enabled: false, retention_days: 14, max_devices: 10, min_expiry_seconds: 60 };

describe("Secure messages: device setup", () => {
  it("offers only the standard mode while the server has post-quantum off, and never sends the passphrase", async () => {
    const create = vi.spyOn(SecureDevice, "create").mockResolvedValue({} as SecureDevice);
    const onReady = vi.fn();
    const user = userEvent.setup();
    render(<DeviceSetup userId="u_ada" config={CFG} store={memoryStore()} onReady={onReady} />);
    expect(screen.queryByLabelText("Encryption")).toBeNull();
    expect(screen.getByText(/private key never leaves this device/)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Passphrase \(at least/), "short");
    await user.type(screen.getByLabelText("Passphrase again"), "short");
    await user.click(screen.getByRole("button", { name: /Create keys/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/at least 12/);
    expect(create).not.toHaveBeenCalled();
    await user.clear(screen.getByLabelText(/Passphrase \(at least/));
    await user.clear(screen.getByLabelText("Passphrase again"));
    await user.type(screen.getByLabelText(/Passphrase \(at least/), "long enough passphrase");
    await user.type(screen.getByLabelText("Passphrase again"), "long enough passphrase");
    await user.click(screen.getByRole("button", { name: /Create keys/ }));
    await vi.waitFor(() => expect(onReady).toHaveBeenCalled());
    expect(create).toHaveBeenCalledWith(expect.objectContaining({ mode: "openpgp", userId: "u_ada", passphrase: "long enough passphrase" }));
  });

  it("offers the post-quantum mode when the API says it is enabled", () => {
    render(<DeviceSetup userId="u_ada" config={{ ...CFG, suites: ["agora-e2e/v1", "openpgp"], pq_enabled: true }} store={memoryStore()} onReady={vi.fn()} />);
    const sel = screen.getByLabelText("Encryption");
    expect(within(sel).getAllByRole("option").map((o) => o.textContent)).toEqual(["Post-quantum (preview)", "Standard (OpenPGP)"]);
  });
});

describe("Secure messages: full screen with two simulated devices", () => {
  it("sets up, receives, decrypts, replies and verifies; the other device reads the reply", async () => {
    resetSecuremsg({ pq: true });
    const realSeal = localStore.sealNew;
    vi.spyOn(localStore, "sealNew").mockImplementation((p, d, m) => realSeal(p, d, m, 1000));
    const server = mockSecureServer();
    // Lin's device (a second browser) writes to Ada before Ada has a device: nothing to deliver yet.
    const lin = await SecureDevice.create({ api: server.apiFor("u_lin"), store: memoryStore(), userId: "u_lin", mode: "agora-e2e/v1", passphrase: "lin passphrase 123", iterations: 1000 });
    setSession(devSession("u_ada"));
    const user = userEvent.setup();
    render(<AuthProvider><SecureMessagesPage /></AuthProvider>);
    expect(screen.getByText(/Agora cannot read/)).toBeInTheDocument();
    await user.selectOptions(await screen.findByLabelText("Encryption"), "agora-e2e/v1");
    await user.type(screen.getByLabelText(/Passphrase \(at least/), "ada passphrase 456");
    await user.type(screen.getByLabelText("Passphrase again"), "ada passphrase 456");
    await user.click(screen.getByRole("button", { name: /Create keys/ }));
    expect(await screen.findByText(/Device unlocked/, {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(JSON.stringify(server.devices())).not.toMatch(/seed|ada passphrase/);
    // Lin now sends a disappearing message.
    const conv = await lin.startConversation(["u_ada"]);
    await lin.send(conv.conv, "meet at the poster session", 3600);
    expect(JSON.stringify(server.deliveries())).not.toContain("poster");
    await user.click(screen.getByRole("button", { name: "Check for messages" }));
    await user.click(await screen.findByRole("button", { name: /Lin Haoran/ }));
    const thread = await screen.findByRole("region", { name: /Conversation with Lin Haoran/ });
    expect(within(thread).getByText("meet at the poster session")).toBeInTheDocument();
    expect(within(thread).getByText(/disappears in (60 min|1 h)/)).toBeInTheDocument();
    // Safety number: same digits Lin sees.
    await user.click(within(thread).getByRole("button", { name: "Verify" }));
    const linView = await lin.contactKeys("u_ada");
    expect(await within(thread).findByLabelText("Safety number")).toHaveTextContent(linView.safety_number!.split(" ").slice(0, 4).join(" "));
    await user.click(within(thread).getByRole("button", { name: /mark verified/ }));
    expect(await within(thread).findByText("verified")).toBeInTheDocument();
    // Reply; Lin's device decrypts it.
    await user.type(within(thread).getByLabelText("Message"), "see you there");
    await user.click(within(thread).getByRole("button", { name: "Send encrypted" }));
    expect(await within(thread).findByText("see you there")).toBeInTheDocument();
    expect(await lin.sync()).toEqual({ received: 1, rejected: 0 });
    expect(lin.messages(conv.conv).map((m) => m.body)).toEqual(["meet at the poster session", "see you there"]);
    // Local storage holds only the sealed blob.
    expect(JSON.stringify({ ...window.localStorage })).not.toMatch(/poster|see you there/);
  }, 60_000);

  it("formats expiry times", () => {
    const m = { id: "m", conv: "c", from_user: "u", body: "", sent: 0, outgoing: false, expires_at: new Date(10 * 86400_000).toISOString() };
    expect(expiryText(m, 0)).toBe("disappears in 10 d");
    expect(expiryText({ ...m, expires_at: null })).toBeNull();
  });
});
