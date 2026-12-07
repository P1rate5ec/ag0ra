import { describe, expect, it } from "vitest";
import {
  exportIdentity, generateIdentity, importIdentity, loadWrappedIdentity, saveWrappedIdentity, toNonExtractable,
  unwrapKey, wrapKey,
} from "../crypto";

describe("vault identity storage (IndexedDB, not localStorage)", () => {
  it("saves to the keystore and never to localStorage", async () => {
    const w = await exportIdentity(await generateIdentity(), "correct horse battery", 1000);
    await saveWrappedIdentity("u_ada", w);
    expect(Object.keys(localStorage)).toHaveLength(0);
    expect(await loadWrappedIdentity("u_ada")).toEqual(w);
    expect(await loadWrappedIdentity("u_bob")).toBeNull();
  });

  it("migrates a legacy localStorage copy once, then deletes it", async () => {
    const w = await exportIdentity(await generateIdentity(), "correct horse battery", 1000);
    localStorage.setItem("agora.vault.identity.u_ada", JSON.stringify(w));
    expect(await loadWrappedIdentity("u_ada")).toEqual(w);
    expect(localStorage.getItem("agora.vault.identity.u_ada")).toBeNull();
    expect(await loadWrappedIdentity("u_ada")).toEqual(w);
  });

  it("holds unlocked keys non-extractable", async () => {
    const fresh = await generateIdentity();
    const w = await exportIdentity(fresh, "correct horse battery", 1000);
    const locked = await toNonExtractable(fresh);
    expect(locked.privateKey.extractable).toBe(false);
    await expect(crypto.subtle.exportKey("jwk", locked.privateKey)).rejects.toThrow();
    const back = await importIdentity(w, "correct horse battery");
    expect(back.privateKey.extractable).toBe(false);
    const env = await wrapKey(new Uint8Array(32).fill(3), back.publicKeyB64);
    expect(Array.from(await unwrapKey(env, locked))).toEqual(Array(32).fill(3));
  });
});
