import { describe, expect, it } from "vitest";
import v from "./recovery-vectors.json";
import { combine, defaultThreshold, gfInv, gfMul, split } from "../shamir";
import {
  combineShares, decryptBackup, encryptBackup, formatRecoveryKey, generateRecoveryKey, identityFromBundle, keyCheck,
  loadTempIdentity, makeShareEnvelopes, newTempIdentity, parseRecoveryKey, readSharePayload, revealIdentity, rewrapShare,
  safetyCode, clearTempIdentity, type RecoveryBundle,
} from "../recovery";
import { exportIdentity, generateIdentity, importIdentityRaw, unwrapKey, wrapKey, type Envelope } from "@/lib/vault/crypto";

const hex = (h: string) => new Uint8Array(h.match(/../g)!.map((x) => parseInt(x, 16)));
const toHex = (b: Uint8Array) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
const detRand = (n: number) => new Uint8Array(Array.from({ length: n }, (_, i) => (7 * i + 3) % 256));

describe("Shamir over GF(256)", () => {
  it("matches the FIPS-197 multiplication examples and has inverses", () => {
    expect(gfMul(0x57, 0x83)).toBe(0xc1);
    expect(gfMul(0x57, 0x13)).toBe(0xfe);
    for (let a = 1; a < 256; a++) expect(gfMul(a, gfInv(a))).toBe(1);
    expect(() => gfInv(0)).toThrow();
  });

  it("matches the Python reference shares byte for byte", () => {
    expect(split(new Uint8Array([0x2a]), 3, 2, (n) => new Uint8Array(n).fill(7)).map(toHex)).toEqual(["012d", "0224", "0323"]);
    expect(split(hex(v.key_hex), 5, 3, detRand).map(toHex)).toEqual(v.shares_hex);
    expect(toHex(combine(v.shares_hex.slice(2).map(hex)))).toBe(v.key_hex);
  });

  it("recovers from any t shares and not from fewer", () => {
    const secret = generateRecoveryKey();
    for (const [n, t] of [[3, 2], [4, 3], [5, 3], [5, 5]] as const) {
      const sh = split(secret, n, t);
      expect(combine(sh.slice(0, t))).toEqual(secret);
      expect(combine(sh.slice(n - t).reverse())).toEqual(secret);
      expect(combine(sh)).toEqual(secret);
      if (t > 2) expect(combine(sh.slice(0, t - 1))).not.toEqual(secret);
    }
  });

  it("rejects bad parameters and bad shares", () => {
    const s = generateRecoveryKey();
    expect(() => split(s, 3, 1)).toThrow();
    expect(() => split(s, 2, 3)).toThrow();
    const sh = split(s, 3, 2);
    expect(() => combine([sh[0]!, sh[0]!])).toThrow();
    expect(() => combine([sh[0]!])).toThrow();
    expect([3, 4, 5].map(defaultThreshold)).toEqual([2, 3, 3]);
  });
});

describe("recovery key and backup (agora-vault-recovery/v1)", () => {
  it("formats and parses the key like Python, tolerating case, spaces and look-alikes", async () => {
    const key = hex(v.key_hex);
    expect(await formatRecoveryKey(key)).toBe(v.key_text);
    expect(await parseRecoveryKey(v.key_text.toLowerCase().replace(/-/g, " ").replace(/0/g, "o"))).toEqual(key);
    const typo = (v.key_text[0] === "1" ? "2" : "1") + v.key_text.slice(1);
    await expect(parseRecoveryKey(typo)).rejects.toThrow(/typo|recovery key/);
    await expect(parseRecoveryKey("ABCD")).rejects.toThrow();
  });

  it("decrypts the Python backup and computes the same key check", async () => {
    const key = hex(v.key_hex);
    expect(await keyCheck(key)).toBe(v.key_check);
    expect(await decryptBackup(key, v.user_id, v.backup)).toEqual(v.bundle);
    await expect(decryptBackup(key, "u_other", v.backup)).rejects.toThrow();
    await expect(decryptBackup(generateRecoveryKey(), v.user_id, v.backup)).rejects.toThrow(/does not match/);
  });

  it("round-trips a real identity through backup and restore", async () => {
    const fresh = await generateIdentity();
    const w = await exportIdentity(fresh, "correct horse battery", 1000);
    const vault = await revealIdentity(w, "correct horse battery");
    await expect(revealIdentity(w, "wrong passphrase")).rejects.toThrow(/Wrong passphrase/);
    const key = generateRecoveryKey();
    const bundle: RecoveryBundle = { v: 1, created: new Date().toISOString(), vault };
    const body = await encryptBackup(key, "u_ada", bundle);
    expect(JSON.stringify(body)).not.toContain(vault.private_key);
    const back = await identityFromBundle(await decryptBackup(await parseRecoveryKey(await formatRecoveryKey(key)), "u_ada", body));
    const env = await wrapKey(new Uint8Array(32).fill(9), fresh.publicKeyB64);
    expect(Array.from(await unwrapKey(env, back))).toEqual(Array(32).fill(9));
  });
});

describe("trusted contacts", () => {
  it("opens the Python share envelope and re-wraps it only for the right owner", async () => {
    const contact = await importIdentityRaw(v.contact_private_raw_b64, v.contact_public_b64);
    const { share, payload } = readSharePayload(await unwrapKey(v.share_envelope as Envelope, contact));
    expect(toHex(share)).toBe(v.shares_hex[0]);
    expect(payload.owner_id).toBe("u_ada");
    expect(await safetyCode(v.contact_public_b64)).toBe(v.safety_code);
    const temp = await generateIdentity();
    await expect(rewrapShare(v.share_envelope as Envelope, contact, temp.publicKeyB64, "u_mallory")).rejects.toThrow(/someone else/);
  });

  it("splits to contacts, re-wraps to a temporary key and recombines", async () => {
    const key = generateRecoveryKey();
    const contacts = await Promise.all([0, 1, 2, 3, 4].map(() => generateIdentity()));
    const envs = await makeShareEnvelopes(key, "u_ada", 3, contacts.map((c, i) => ({ id: `u_c${i}`, publicKeyB64: c.publicKeyB64 })));
    expect(JSON.stringify(envs)).not.toContain(toHex(key));
    const temp = await newTempIdentity("u_ada");
    expect(temp.privateKey.extractable).toBe(false);
    const stored = await loadTempIdentity("u_ada");
    expect(stored?.publicKeyB64).toBe(temp.publicKeyB64);
    const rewrapped = await Promise.all([1, 3, 4].map((i) => rewrapShare(envs[i]!.envelope, contacts[i]!, temp.publicKeyB64, "u_ada")));
    expect(await combineShares(rewrapped, stored!, "u_ada")).toEqual(key);
    await expect(combineShares(rewrapped.slice(0, 2), stored!, "u_ada")).rejects.toThrow(/Not enough/);
    await clearTempIdentity("u_ada");
    expect(await loadTempIdentity("u_ada")).toBeNull();
  });
});
