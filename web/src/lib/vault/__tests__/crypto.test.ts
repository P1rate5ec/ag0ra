import { describe, expect, it } from "vitest";
import v from "./vectors.json";
import {
  b64d, b64e, decryptEntry, decryptMeta, encryptEntry, exportIdentity, generateIdentity, importIdentity,
  importIdentityRaw, sha256Hex, unwrapKey, wrapKey, type Envelope,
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
