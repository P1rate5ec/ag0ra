// @vitest-environment node
import { describe, expect, it } from "vitest";
import { makeSecureServer } from "@/lib/api/mock/securemsg";
import { SecureDevice, parseEnvelope, PREKEY_ROTATE_MS } from "../client";
import { loadBlob, memoryStore } from "../localStore";
import { pgpSafetyNumber } from "../safety";

// openpgp.js needs Node's own Uint8Array realm (see openpgp.test.ts); the shared setup clears window storage.
const g = globalThis as unknown as { window?: unknown };
g.window ??= { sessionStorage: { clear() {} }, localStorage: { clear() {} } };

const PASS_A = "correct horse battery";
const PASS_B = "staple gun lighthouse";
const FAST = 1000; // PBKDF2 rounds for tests only

async function pair(mode: "openpgp" | "agora-e2e/v1") {
  const server = makeSecureServer({ pq: mode !== "openpgp" });
  const storeA = memoryStore();
  const storeB = memoryStore();
  const alice = await SecureDevice.create({ api: server.apiFor("u_alice"), store: storeA, userId: "u_alice", mode, passphrase: PASS_A, iterations: FAST });
  const bob = await SecureDevice.create({ api: server.apiFor("u_bob"), store: storeB, userId: "u_bob", mode, passphrase: PASS_B, iterations: FAST });
  return { server, storeA, storeB, alice, bob };
}

describe.each(["openpgp", "agora-e2e/v1"] as const)("secure messages round trip (%s)", (mode) => {
  it("two devices exchange messages; the server and local storage only ever hold ciphertext", async () => {
    const { server, storeA, storeB, alice, bob } = await pair(mode);
    const conv = await alice.startConversation(["u_bob"]);
    const sent = await alice.send(conv.conv, "draft theorem 4, page 14");
    expect(sent.server_expires_at).toBeTruthy();
    // What the server holds: no plaintext, no private key.
    const wire = JSON.stringify(server.deliveries()) + JSON.stringify(server.devices());
    expect(wire).not.toContain("theorem");
    expect(wire).not.toContain("PRIVATE KEY");
    expect(wire).not.toContain(PASS_A);
    // Bob's device opens it and acknowledges (the server deletes it).
    expect(await bob.sync()).toEqual({ received: 1, rejected: 0 });
    expect(server.deliveries()).toHaveLength(0);
    const got = bob.messages(conv.conv);
    expect(got).toHaveLength(1);
    expect(got[0]).toMatchObject({ body: "draft theorem 4, page 14", from_user: "u_alice", outgoing: false });
    expect(bob.conversations()[0]!.participants).toEqual(["u_alice"]);
    // Reply comes back into the same conversation.
    await bob.send(conv.conv, "looks right");
    await alice.sync();
    expect(alice.messages(conv.conv).map((m) => m.body)).toEqual(["draft theorem 4, page 14", "looks right"]);
    // Local storage is sealed: no plaintext there either, and it reopens only with the passphrase.
    for (const [store, user] of [[storeA, "u_alice"], [storeB, "u_bob"]] as const) {
      const blob = JSON.stringify(loadBlob(store, user));
      expect(blob).not.toContain("theorem");
      expect(blob).not.toContain("PRIVATE KEY");
    }
    await expect(SecureDevice.unlock(server.apiFor("u_bob"), storeB, "u_bob", "wrong passphrase!!")).rejects.toThrow(/Wrong passphrase/);
    const again = await SecureDevice.unlock(server.apiFor("u_bob"), storeB, "u_bob", PASS_B);
    expect(again.messages(conv.conv).map((m) => m.body)).toEqual(["draft theorem 4, page 14", "looks right"]);
  }, 60000);

  it("safety numbers match on both sides and change when a device is added", async () => {
    const { server, storeA, alice, bob } = await pair(mode);
    const a = await alice.contactKeys("u_bob");
    const b = await bob.contactKeys("u_alice");
    expect(a.safety_number).toMatch(/^(\d{5} ){11}\d{5}$/);
    expect(a.safety_number).toBe(b.safety_number);
    expect(a.status).toBe("unverified");
    await alice.markVerified("u_bob", a.safety_number);
    expect((await alice.contactKeys("u_bob")).status).toBe("verified");
    // Bob adds a second device (or someone with Bob's session does): Alice must see the change.
    await SecureDevice.create({ api: server.apiFor("u_bob"), store: memoryStore(), userId: "u_bob", mode, passphrase: PASS_B, iterations: FAST });
    const after = await alice.contactKeys("u_bob");
    expect(after.status).toBe("changed");
    expect(after.devices).toHaveLength(2);
    void storeA;
  }, 60000);

  it("a forged sender is rejected and shows nothing", async () => {
    const { server, alice, bob } = await pair(mode);
    const mallory = await SecureDevice.create({ api: server.apiFor("u_mallory"), store: memoryStore(), userId: "u_mallory", mode, passphrase: "mallory passphrase", iterations: FAST });
    const conv = await mallory.startConversation(["u_bob"]);
    await mallory.send(conv.conv, "hi from alice, honest");
    // Rewrite the server's record so it claims Alice sent it.
    for (const d of server.deliveries()) (d.msg as Record<string, unknown>).sender_user_id = "u_alice";
    expect(await bob.sync()).toEqual({ received: 0, rejected: 1 });
    expect(bob.conversations()).toHaveLength(0);
    void alice;
  }, 60000);

  it("disappearing messages carry a signed expiry and are purged locally", async () => {
    const { alice, bob } = await pair(mode);
    const conv = await alice.startConversation(["u_bob"]);
    await alice.send(conv.conv, "self-destructs", 3600);
    await bob.sync();
    const m = bob.messages(conv.conv)[0]!;
    expect(Date.parse(m.expires_at!) - m.sent).toBe(3600_000);
    expect(bob.purgeExpired(Date.now() + 3601_000)).toBe(1);
    expect(bob.messages(conv.conv)).toHaveLength(0);
  }, 60000);
});

describe("details", () => {
  it("refuses the post-quantum suite when the server has it off", async () => {
    const server = makeSecureServer();
    await expect(SecureDevice.create({ api: server.apiFor("u1"), store: memoryStore(), userId: "u1", mode: "agora-e2e/v1", passphrase: PASS_A, iterations: FAST }))
      .rejects.toThrow(/not enabled/);
  });

  it("rotates the post-quantum prekey weekly, keeping identity keys", async () => {
    const { alice, bob } = await pair("agora-e2e/v1");
    expect(await bob.rotateIfDue()).toBe(false);
    const before = await alice.contactKeys("u_bob");
    expect(await bob.rotateIfDue(Date.now() + PREKEY_ROTATE_MS + 1)).toBe(true);
    expect((await alice.contactKeys("u_bob")).safety_number).toBe(before.safety_number);
    const conv = await alice.startConversation(["u_bob"]);
    await alice.send(conv.conv, "after rotation");
    expect((await bob.sync()).received).toBe(1);
  }, 60000);

  it("treats text without an envelope as plain text from another program", () => {
    expect(parseEnvelope("hello", "u_a", "u_b", 5)).toMatchObject({ body: "hello", to: ["u_a", "u_b"], expires_at: null });
  });

  it("orders safety-number halves so both sides agree", () => {
    expect(pgpSafetyNumber("a", ["AA"], "b", ["BB"])).toBe(pgpSafetyNumber("b", ["BB"], "a", ["AA"]));
  });
});
