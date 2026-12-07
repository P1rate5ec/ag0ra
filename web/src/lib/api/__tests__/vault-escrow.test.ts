import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { vault } from "../vault";
import { escrow } from "../escrow";
import { setMockMode } from "../http";
import { resetMock } from "../mock/router";
import { decryptEntry, encryptEntry, generateIdentity, unwrapKey, wrapKey } from "@/lib/vault/crypto";

function fetchSpy(payload: unknown = {}) {
  const f = vi.fn<(u: string, i?: RequestInit) => Promise<Response>>(async () => new Response(JSON.stringify(payload), { status: 200 }));
  vi.stubGlobal("fetch", f);
  return f;
}

describe("vault client wire format", () => {
  beforeEach(() => setMockMode(false));
  afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); });
  it("PUT /vault/keys/me with the raw public key", async () => {
    const f = fetchSpy();
    await vault.putMyKey("AAAA");
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/vault\/keys\/me$/);
    expect(f.mock.calls[0]![1]!.method).toBe("PUT");
    expect(JSON.parse(String(f.mock.calls[0]![1]!.body))).toEqual({ public_key: "AAAA" });
  });
  it("POST shares with recipient, envelope and expiry hours", async () => {
    const f = fetchSpy();
    const env = { v: 1 as const, alg: "x25519-hkdf-sha256-aes256gcm", epk: "e", nonce: "n", ct: "c" };
    await vault.share("ve 1", "u_bob", env, 72);
    expect(f.mock.calls[0]![0]).toMatch(/\/v1\/vault\/entries\/ve%201\/shares$/);
    expect(JSON.parse(String(f.mock.calls[0]![1]!.body))).toEqual({ recipient_id: "u_bob", wrapped_key: env, expires_in_hours: 72 });
  });
  it("opens share content and revokes", async () => {
    const f = fetchSpy({ share_id: "s" });
    await vault.openShare("s1");
    await vault.revoke("s1");
    expect(f.mock.calls.map((c) => c[0])).toEqual([expect.stringMatching(/\/vault\/shares\/s1\/content$/), expect.stringMatching(/\/vault\/shares\/s1\/revoke$/)]);
  });
});

describe("vault end to end on the mock server (ciphertext only)", () => {
  beforeEach(() => { setMockMode(true); resetMock(); });
  afterEach(() => setMockMode(null));
  it("create, list without content, reopen, share to another key", async () => {
    const me = await generateIdentity();
    await vault.putMyKey(me.publicKeyB64);
    const { body } = await encryptEntry("secret plan", me.publicKeyB64);
    const created = await vault.create(body);
    expect(created).not.toHaveProperty("ciphertext");
    const [listed] = await vault.list();
    expect(listed!.sha256).toBe(body.sha256);
    const full = await vault.get(created.id);
    const k = await unwrapKey(full.owner_wrapped_key!, me);
    expect(await decryptEntry(full.ciphertext!, full.nonce!, k)).toBe("secret plan");
    const friend = await generateIdentity();
    const share = await vault.share(created.id, "u_ada", await wrapKey(k, friend.publicKeyB64), 24);
    expect(share.state).toBe("active");
    const content = await vault.openShare(share.id);
    expect(await decryptEntry(content.ciphertext, content.nonce, await unwrapKey(content.wrapped_key, friend))).toBe("secret plan");
    await vault.revoke(share.id);
    await expect(vault.openShare(share.id)).rejects.toMatchObject({ status: 410 });
  });
});

describe("escrow client", () => {
  afterEach(() => { setMockMode(null); vi.unstubAllGlobals(); });
  it("posts milestone actions to the router paths", async () => {
    setMockMode(false);
    const f = fetchSpy({});
    await escrow.deliver("d1", "m1", "done");
    await escrow.approve("d1", "m1");
    await escrow.arbiterRespond("d1", true);
    expect(f.mock.calls.map((c) => c[0])).toEqual([
      expect.stringMatching(/\/v1\/escrow\/deals\/d1\/milestones\/m1\/deliver$/),
      expect.stringMatching(/\/v1\/escrow\/deals\/d1\/milestones\/m1\/approve$/),
      expect.stringMatching(/\/v1\/escrow\/deals\/d1\/arbiter\/respond$/),
    ]);
    expect(JSON.parse(String(f.mock.calls[0]![1]!.body))).toEqual({ note: "done", file_hashes: [] });
  });
  it("walks a deal through the mock state machine", async () => {
    setMockMode(true);
    resetMock();
    const d = await escrow.create({ seller_id: "u_grace", title: "T", milestones: [{ description: "a", amount_minor: 100 }] });
    expect(d.state).toBe("draft");
    expect((await escrow.propose(d.id)).state).toBe("proposed");
    expect((await escrow.cancel(d.id)).state).toBe("cancelled");
  });
});
