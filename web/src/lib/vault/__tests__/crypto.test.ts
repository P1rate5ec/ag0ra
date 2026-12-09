import { describe, expect, it } from "vitest";
import v from "./vectors.json";
import {
  b64d, b64e, COMMIT_LEGACY, COMMIT_V2, commitment, commitSalt, decryptEntry, decryptMeta, encryptEntry, exportIdentity,
  generateIdentity, importIdentity, importIdentityRaw, sha256Hex, unwrapKey, verifyCommitment, wrapKey, type Envelope,
} from "../crypto";

describe("agora-vault/v1 against the Python reference vectors", () => {
  it("unwraps the Python owner envelope and decrypts content and meta", async () => {
    const id = await importIdentityRaw(v.private_key_raw_b64, v.public_key_b64);
    const k = await unwrapKey(v.owner_wrapped_key as Envelope, id);
    expect(b64e(k)).toBe(v.entry_key_b64);
    expect(await decryptEntry(v.ciphertext, v.nonce, k)).toBe(v.plaintext_utf8);
    expect(await decryptMeta(v.encrypted_meta, k)).toEqual({ title: "Fungi" });
  });

  it("computes the same sha256 as Python", async () => {
    expect(await sha256Hex(new TextEncoder().encode(v.plaintext_utf8))).toBe(v.sha256);
  });

  it("rejects a tampered envelope", async () => {
    const id = await importIdentityRaw(v.private_key_raw_b64, v.public_key_b64);
    const env = { ...(v.owner_wrapped_key as Envelope) };
    const ct = b64d(env.ct);
    ct[0] = (ct[0] ?? 0) ^ 1;
    env.ct = b64e(ct);
    await expect(unwrapKey(env, id)).rejects.toThrow();
  });
});

describe("web round trips", () => {
  it("encrypts, wraps to self, shares to another key", async () => {
    const owner = await generateIdentity();
    const friend = await generateIdentity();
    const { body } = await encryptEntry("hello vault", owner.publicKeyB64, { title: "t" });
    expect(body.owner_wrapped_key.alg).toBe("x25519-hkdf-sha256-aes256gcm");
    expect(b64d(body.owner_wrapped_key.epk)).toHaveLength(32);
    const k = await unwrapKey(body.owner_wrapped_key, owner);
    const share = await wrapKey(k, friend.publicKeyB64);
    const k2 = await unwrapKey(share, friend);
    expect(await decryptEntry(body.ciphertext, body.nonce, k2)).toBe("hello vault");
    await expect(unwrapKey(share, owner)).rejects.toThrow();
  });

  it("wraps to the Python vector public key in a way the matching private key opens", async () => {
    const id = await importIdentityRaw(v.private_key_raw_b64, v.public_key_b64);
    const env = await wrapKey(b64d(v.entry_key_b64), v.public_key_b64);
    expect(b64e(await unwrapKey(env, id))).toBe(v.entry_key_b64);
  });

  it("exports and imports a passphrase-wrapped identity", async () => {
    const id = await generateIdentity();
    const w = await exportIdentity(id, "correct horse battery", 1000);
    const back = await importIdentity(w, "correct horse battery");
    const env = await wrapKey(new Uint8Array(32).fill(7), id.publicKeyB64);
    expect(Array.from(await unwrapKey(env, back))).toEqual(Array(32).fill(7));
    await expect(importIdentity(w, "wrong passphrase!")).rejects.toThrow(/passphrase/);
  });
});

describe("salted content commitment (hmac-sha256-salted/v2, Kimi H3)", () => {
  const te = new TextEncoder();

  it("matches the Python reference commitment", async () => {
    expect(await commitment(te.encode(v.plaintext_utf8), b64d(v.commit_salt_b64))).toBe(v.commitment_v2);
  });

  it("seals a keyed commitment, never the plain SHA-256, and keeps the salt inside encrypted_meta", async () => {
    const owner = await generateIdentity();
    const { body, key } = await encryptEntry("yes", owner.publicKeyB64, { title: "t" });
    expect(body.commit_alg).toBe(COMMIT_V2);
    expect(body.sha256).not.toBe(await sha256Hex(te.encode("yes")));
    expect(JSON.stringify(body)).not.toContain("commit_salt");
    const meta = await decryptMeta(body.encrypted_meta, key);
    expect(meta.title).toBe("t");
    const salt = commitSalt(meta);
    expect(salt).toHaveLength(32);
    expect(await verifyCommitment(body.sha256, te.encode("yes"), salt)).toBe(true);
    expect(await verifyCommitment(body.sha256, te.encode("no"), salt)).toBe(false);
    expect(await verifyCommitment(body.sha256, te.encode("yes"), new Uint8Array(32))).toBe(false);
  });

  it("gives unrelated commitments for equal plaintexts and always sends encrypted_meta", async () => {
    const owner = await generateIdentity();
    const a = await encryptEntry("same", owner.publicKeyB64);
    const b = await encryptEntry("same", owner.publicKeyB64);
    expect(a.body.sha256).not.toBe(b.body.sha256);
    expect(a.body.encrypted_meta.ct).toBeTruthy();
    expect(commitSalt(await decryptMeta(a.body.encrypted_meta, a.key))).toHaveLength(32);
  });

  it("still verifies legacy sha256 entries", async () => {
    expect(await verifyCommitment(v.sha256, te.encode(v.plaintext_utf8), null, COMMIT_LEGACY)).toBe(true);
    expect(commitSalt({ title: "Fungi" })).toBeNull();
  });
});
