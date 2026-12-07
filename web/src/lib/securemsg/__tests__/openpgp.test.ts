// @vitest-environment node
import { describe, expect, it } from "vitest";
import { decryptFrom, encryptTo, fingerprintOf, generateKey } from "../openpgp";

// openpgp.js needs Node's own Uint8Array realm (jsdom's breaks it). The shared setup file clears window storage
// after each test, so give it a stand-in here.
const g = globalThis as unknown as { window?: unknown };
g.window ??= { sessionStorage: { clear() {} }, localStorage: { clear() {} } };

describe("OpenPGP option", () => {
  it("signs, encrypts, decrypts and insists on the sender's signature", async () => {
    const a = await generateKey("pen-name-a", "correct horse battery");
    const b = await generateKey("pen-name-b", "staple gun lighthouse");
    const m = await encryptTo("lab notebook p.14", [b.publicKey, a.publicKey], a.privateKey, "correct horse battery");
    expect(m.startsWith("-----BEGIN PGP MESSAGE-----")).toBe(true);
    expect(a.publicKey).not.toContain("@");
    expect(await decryptFrom(m, a.publicKey, b.privateKey, "staple gun lighthouse")).toBe("lab notebook p.14");
    const mallory = await generateKey("mallory", "mallory passphrase");
    await expect(decryptFrom(m, mallory.publicKey, b.privateKey, "staple gun lighthouse")).rejects.toThrow();
    expect((await fingerprintOf(a.publicKey)).length).toBe(64); // v6 fingerprint = SHA-256
  }, 30000);
});
