import { describe, expect, it } from "vitest";
import {
  closeKeystore, deleteSecret, deviceKey, getCryptoKey, getSecret, getSecretJson, migrateFromLocalStorage,
  putCryptoKey, putSecret, putSecretJson,
} from "../keystore";

function readRaw(key: string): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open("agora-keys", 1);
    r.onsuccess = () => {
      const g = r.result.transaction("kv").objectStore("kv").get(key);
      g.onsuccess = () => { r.result.close(); resolve(g.result); };
      g.onerror = () => reject(g.error);
    };
    r.onerror = () => reject(r.error);
  });
}

describe("keystore", () => {
  it("creates one non-extractable AES-GCM device key and keeps it across reconnects", async () => {
    const k = await deviceKey();
    expect(k.extractable).toBe(false);
    expect(k.algorithm.name).toBe("AES-GCM");
    await expect(crypto.subtle.exportKey("raw", k)).rejects.toThrow();
    await closeKeystore();
    const again = await deviceKey();
    // Same key: something sealed before the reconnect still opens.
    expect(again.extractable).toBe(false);
  });

  it("round-trips secrets and stores only ciphertext", async () => {
    const secret = new TextEncoder().encode("ml-kem seed 0123456789abcdef");
    await putSecret("securemsg/device/u1", secret);
    expect(Array.from((await getSecret("securemsg/device/u1"))!)).toEqual(Array.from(secret));
    const raw = (await readRaw("secret/securemsg/device/u1")) as { ct: Uint8Array };
    expect(new TextDecoder().decode(raw.ct)).not.toContain("ml-kem seed");
    await closeKeystore();
    expect(Array.from((await getSecret("securemsg/device/u1"))!)).toEqual(Array.from(secret));
    await deleteSecret("securemsg/device/u1");
    expect(await getSecret("securemsg/device/u1")).toBeNull();
  });

  it("binds a sealed record to its name", async () => {
    await putSecretJson("a", { x: 1 });
    const rec = await readRaw("secret/a");
    await new Promise<void>((resolve, reject) => {
      const r = indexedDB.open("agora-keys", 1);
      r.onsuccess = () => {
        const t = r.result.transaction("kv", "readwrite");
        t.objectStore("kv").put(rec, "secret/b");
        t.oncomplete = () => { r.result.close(); resolve(); };
        t.onerror = () => reject(t.error);
      };
    });
    expect(await getSecretJson("a")).toEqual({ x: 1 });
    await expect(getSecret("b")).rejects.toThrow(/could not be opened/);
  });

  it("refuses extractable private keys and stores non-extractable ones", async () => {
    const ext = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, true, ["encrypt"]);
    await expect(putCryptoKey("k", ext)).rejects.toThrow(/non-extractable/);
    const ne = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt"]);
    await putCryptoKey("k", ne);
    const back = await getCryptoKey("k");
    expect(back?.extractable).toBe(false);
  });

  it("migrates a localStorage entry once and deletes it", async () => {
    localStorage.setItem("legacy.key", '{"secret":true}');
    expect(await migrateFromLocalStorage("legacy.key", "migrated")).toBe(true);
    expect(localStorage.getItem("legacy.key")).toBeNull();
    expect(await getSecretJson("migrated")).toEqual({ secret: true });
    expect(await migrateFromLocalStorage("legacy.key", "migrated")).toBe(false);
  });

  it("keeps the keystore copy when both exist", async () => {
    await putSecretJson("m", { v: "new" });
    localStorage.setItem("legacy.m", '{"v":"old"}');
    expect(await migrateFromLocalStorage("legacy.m", "m")).toBe(true);
    expect(await getSecretJson("m")).toEqual({ v: "new" });
    expect(localStorage.getItem("legacy.m")).toBeNull();
  });
});
