import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { setMockMode } from "@/lib/api/http";
import { mockHandle, resetMock } from "@/lib/api/mock/router";
import { mockEndRecoveryWait, vaultBackupMock } from "@/lib/api/mock/vaultbackup";
import { vaultMock } from "@/lib/api/mock/vault";
import { requests } from "@/lib/api/requests";
import { AuthProvider } from "@/lib/auth/AuthProvider";
import { devSession, setSession } from "@/lib/auth/session";
import {
  encryptBackup, generateRecoveryKey, formatRecoveryKey, makeShareEnvelopes, revealIdentity, rewrapShare, safetyCode,
  type RecoveryBundle,
} from "@/lib/crypto/recovery";
import { b64e, exportIdentity, generateIdentity, loadWrappedIdentity, saveWrappedIdentity, type Envelope, type Identity } from "@/lib/vault/crypto";
import { VaultRecoverySection } from "../KeyBackup";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }), usePathname: () => "/settings", useSearchParams: () => new URLSearchParams() }));

const PASS = "correct horse battery";
let sent: string[] = [];

/** Real HTTP path with fetch stubbed onto the mock router, so every request body the browser would send is captured. */
function stubNetwork() {
  setMockMode(false);
  sent = [];
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const u = new URL(url);
    const path = u.pathname.replace(/^.*\/v1/, "");
    if (init.body) sent.push(String(init.body));
    try {
      const out = await mockHandle(init.method ?? "GET", path, init.body ? JSON.parse(String(init.body)) : undefined, Object.fromEntries(u.searchParams));
      return new Response(JSON.stringify(out ?? null), { status: 200, headers: { "Content-Type": "application/json" } });
    } catch (e) {
      const status = (e as { status?: number }).status ?? 500;
      return new Response(JSON.stringify({ detail: (e as Error).message }), { status, headers: { "Content-Type": "application/json" } });
    }
  });
}

async function storeIdentity(userId = "u_ada"): Promise<{ id: Identity; priv: string }> {
  const id = await generateIdentity();
  const w = await exportIdentity(id, PASS, 1000);
  await saveWrappedIdentity(userId, w);
  vaultMock("PUT", "/vault/keys/me", { public_key: id.publicKeyB64 }, userId);
  return { id, priv: (await revealIdentity(w, PASS)).private_key };
}

async function contacts(n: number) {
  const ids = await Promise.all(Array.from({ length: n }, () => generateIdentity()));
  const list = ids.map((id, i) => ({ user_id: `u_c${i}`, display_name: `Contact ${i}`, conversation_id: null }));
  ids.forEach((id, i) => vaultMock("PUT", "/vault/keys/me", { public_key: id.publicKeyB64 }, `u_c${i}`));
  vi.spyOn(requests, "connections").mockResolvedValue(list as Awaited<ReturnType<typeof requests.connections>>);
  return ids;
}

const renderSection = () => render(<AuthProvider><VaultRecoverySection iterations={1000} /></AuthProvider>);

beforeEach(() => {
  resetMock();
  setSession(devSession("u_ada"));
  stubNetwork();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  setMockMode(null);
});

describe("Vault recovery settings", () => {
  it("shows the key once, requires a group typed back, then saves trusted contacts with no key material sent", async () => {
    const { priv } = await storeIdentity();
    await contacts(3);
    const user = userEvent.setup();
    renderSection();
    await user.type(await screen.findByLabelText("Your vault passphrase"), PASS);
    await user.click(screen.getByRole("button", { name: "Set up a recovery key" }));
    const shown = (await screen.findByTestId("recovery-key")).textContent!;
    const groups = shown.split("-");
    expect(groups).toHaveLength(14);
    const label = screen.getByLabelText(/type group \d+/).closest(".field")!.querySelector("label")!.textContent!;
    const n = Number(/group (\d+)/.exec(label)![1]);
    await user.type(screen.getByLabelText(/type group/), n === 1 ? "ZZZZ" : groups[0]!);
    await user.click(screen.getByRole("button", { name: "I saved it, turn on recovery" }));
    expect(await screen.findByText(/does not match/)).toBeInTheDocument();
    await user.clear(screen.getByLabelText(/type group/));
    await user.type(screen.getByLabelText(/type group/), groups[n - 1]!.toLowerCase());
    await user.click(screen.getByRole("button", { name: "I saved it, turn on recovery" }));
    expect(await screen.findByText(/Recovery key saved/)).toBeInTheDocument();
    expect(screen.queryByTestId("recovery-key")).toBeNull();

    for (const name of ["Contact 0", "Contact 1", "Contact 2"]) await user.click(await screen.findByLabelText(name));
    expect(screen.getByLabelText("How many must approve")).toHaveValue("2");
    await user.click(screen.getByRole("button", { name: "Save trusted contacts" }));
    expect(await screen.findByText(/Any 2 of these 3 people/)).toBeInTheDocument();

    // Nothing the browser sent contains the recovery key (any form) or the identity private key.
    const all = sent.join("\n");
    expect(sent.length).toBeGreaterThanOrEqual(2);
    const windows = groups.slice(0, 12).map((_, i) => groups.slice(i, i + 3).join(""));
    for (const secret of [shown, shown.replace(/-/g, ""), ...windows, priv]) {
      expect(all).not.toContain(secret);
    }
    expect(all).not.toContain(PASS);
  }, 30_000);

  it("restores the vault key on a new device with the recovery key", async () => {
    const old = await generateIdentity();
    const w = await exportIdentity(old, PASS, 1000);
    vaultMock("PUT", "/vault/keys/me", { public_key: old.publicKeyB64 }, "u_ada");
    const key = generateRecoveryKey();
    const bundle: RecoveryBundle = { v: 1, created: "2026-12-07T00:00:00Z", vault: await revealIdentity(w, PASS) };
    vaultBackupMock("PUT", "/vault/keys/me/backup", await encryptBackup(key, "u_ada", bundle), "u_ada");
    const user = userEvent.setup();
    renderSection();
    await user.click(await screen.findByText("Restore with my recovery key"));
    const form = screen.getByRole("form", { name: "Restore with recovery key" });
    await user.type(within(form).getByLabelText("Recovery key"), (await formatRecoveryKey(key)).toLowerCase());
    await user.type(within(form).getByLabelText(/^New passphrase/), "new device pass");
    await user.type(within(form).getByLabelText("Repeat new passphrase"), "new device pass");
    await user.click(within(form).getByRole("button", { name: "Restore my vault key" }));
    expect(await screen.findByText(/Vault key restored on this device\. Open/, {}, { timeout: 10_000 })).toBeInTheDocument();
    expect((await loadWrappedIdentity("u_ada"))?.public_key).toBe(old.publicKeyB64);
  }, 30_000);

  it("recovers with trusted contacts after the waiting period", async () => {
    const old = await generateIdentity();
    const w = await exportIdentity(old, PASS, 1000);
    vaultMock("PUT", "/vault/keys/me", { public_key: old.publicKeyB64 }, "u_ada");
    const key = generateRecoveryKey();
    vaultBackupMock("PUT", "/vault/keys/me/backup", await encryptBackup(key, "u_ada", { v: 1, created: "", vault: await revealIdentity(w, PASS) }), "u_ada");
    const ids = await contacts(3);
    const envs = await makeShareEnvelopes(key, "u_ada", 2, ids.map((c, i) => ({ id: `u_c${i}`, publicKeyB64: c.publicKeyB64 })));
    vaultBackupMock("PUT", "/vault/recovery/contacts", { threshold: 2, shares: envs }, "u_ada");

    const user = userEvent.setup();
    renderSection();
    await user.click(await screen.findByText("Restore with help from my trusted contacts"));
    await user.click(screen.getByRole("button", { name: "Ask my trusted contacts" }));
    await user.click(screen.getByRole("button", { name: "Start" }));
    const code = (await screen.findByTestId("safety-code")).textContent!;
    const req = vaultBackupMock("GET", "/vault/recovery/requests/mine", undefined, "u_ada").out as { id: string; temp_public_key: string };
    expect(await safetyCode(req.temp_public_key)).toBe(code);
    expect(sent.join()).not.toContain(b64e(key));
    for (const i of [0, 2]) {
      const env = await rewrapShare(envs[i]!.envelope as Envelope, ids[i]!, req.temp_public_key, "u_ada");
      vaultBackupMock("POST", `/vault/recovery/requests/${req.id}/approve`, { envelope: env }, `u_c${i}`);
    }
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText(/2 of 2 approvals\. Shares are released after/)).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Finish recovery" })).toBeNull();
    mockEndRecoveryWait();
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    const form = await screen.findByRole("form", { name: "Finish recovery" });
    await user.type(within(form).getByLabelText(/^New passphrase/), "new device pass");
    await user.type(within(form).getByLabelText("Repeat new passphrase"), "new device pass");
    await user.click(within(form).getByRole("button", { name: "Finish recovery" }));
    expect(await screen.findByText(/Vault key restored/, {}, { timeout: 10_000 })).toBeInTheDocument();
    expect((await loadWrappedIdentity("u_ada"))?.public_key).toBe(old.publicKeyB64);
  }, 30_000);

  it("lets a trusted contact approve only with the right safety code, with a clear warning", async () => {
    await storeIdentity("u_ada");
    vaultBackupMock("PUT", "/vault/keys/me/backup", { version: 1, ciphertext: "AA==", nonce: "AA==", key_check: "AA==" }, "u_bob");
    const me = (vaultMock("GET", "/vault/keys/u_ada", undefined, "u_ada").out as { public_key: string }).public_key;
    const others = await Promise.all([1, 2].map(() => generateIdentity()));
    const envs = await makeShareEnvelopes(generateRecoveryKey(), "u_bob", 2, [{ id: "u_ada", publicKeyB64: me }, ...others.map((o, i) => ({ id: `u_x${i}`, publicKeyB64: o.publicKeyB64 }))]);
    vaultBackupMock("PUT", "/vault/recovery/contacts", { threshold: 2, shares: envs }, "u_bob");
    const temp = await generateIdentity();
    vaultBackupMock("POST", "/vault/recovery/requests", { temp_public_key: temp.publicKeyB64 }, "u_bob");

    const user = userEvent.setup();
    renderSection();
    const card = await screen.findByRole("article", { name: /Recovery request from u_bob/ });
    expect(within(card).getByText(/Only approve after you have called/)).toBeInTheDocument();
    await user.click(within(card).getByLabelText(/I spoke to/));
    await user.type(within(card).getByLabelText(/Safety code/), "0000 0000");
    await user.type(within(card).getByLabelText("Your vault passphrase"), PASS);
    await user.click(within(card).getByRole("button", { name: "Approve" }));
    expect(await within(card).findByText(/safety code does not match/)).toBeInTheDocument();
    await user.clear(within(card).getByLabelText(/Safety code/));
    await user.type(within(card).getByLabelText(/Safety code/), await safetyCode(temp.publicKeyB64));
    await user.click(within(card).getByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/Your piece was sent/)).toBeInTheDocument();
    const mine = vaultBackupMock("GET", "/vault/recovery/requests/mine", undefined, "u_bob").out as { approvals: number };
    expect(mine.approvals).toBe(1);
  }, 30_000);
});
