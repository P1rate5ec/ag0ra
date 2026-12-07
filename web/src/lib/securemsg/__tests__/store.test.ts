import { describe, expect, it } from "vitest";
import { newDevice, rotatePrekey } from "../protocol";
import { deleteDeviceState, loadDeviceState, loadOpenpgpKey, saveDeviceState, saveOpenpgpKey } from "../store";
import { closeKeystore } from "@/lib/keystore/keystore";

describe("securemsg device store", () => {
  it("keeps device state in IndexedDB only, sealed, and survives a reconnect", async () => {
    const st = rotatePrekey(newDevice("u_ada"));
    await saveDeviceState(st);
    expect(Object.keys(localStorage)).toHaveLength(0);
    await closeKeystore();
    expect(await loadDeviceState("u_ada")).toEqual(st);
    expect(await loadDeviceState("u_bob")).toBeNull();
    await deleteDeviceState("u_ada");
    expect(await loadDeviceState("u_ada")).toBeNull();
  });

  it("stores the OpenPGP key pair per account", async () => {
    await saveOpenpgpKey("u_ada", { privateKey: "-----BEGIN PGP PRIVATE KEY BLOCK-----x", publicKey: "pub" });
    expect((await loadOpenpgpKey("u_ada"))?.publicKey).toBe("pub");
    expect(await loadOpenpgpKey("u_bob")).toBeNull();
    expect(Object.keys(localStorage)).toHaveLength(0);
  });
});
