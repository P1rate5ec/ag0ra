import { writeFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import pyVector from "../__fixtures__/py-vector.json";
import {
  E2EError, decryptMessage, deviceBundle, encryptMessage, newDevice, pad, rotatePrekey, safetyNumber, unpad, verifyBundle,
  type Bundle, type DeviceState, type InboxItem,
} from "../protocol";

// Test-only keys. These seeds protect nothing.
const vec = pyVector as unknown as {
  sender_bundle: Bundle; sender_device: string; recipient_state: DeviceState; recipient_bundle: Bundle;
  message: { header: InboxItem["header"]; nonce: string; ciphertext: string; deliveries: { device_id: string; wrapped_key: InboxItem["wrapped_key"] }[] };
  safety_number: string;
};

function item(out: typeof vec.message, i = 0): InboxItem {
  return { header: out.header, nonce: out.nonce, ciphertext: out.ciphertext, wrapped_key: out.deliveries[i]!.wrapped_key };
}

describe("agora-e2e/v1 web client", () => {
  it("opens a message written by the Python reference", async () => {
    expect(verifyBundle(vec.sender_bundle)).toBe(true);
    const inner = await decryptMessage(vec.recipient_state, item(vec.message), { [vec.sender_device]: vec.sender_bundle });
    expect(inner.body).toBe("héllo from python ✓ 🔐");
    expect(inner.from_user).toBe("user-alice");
  });

  it("derives the same public keys and safety number as Python", () => {
    const b = deviceBundle(vec.recipient_state);
    expect(b.ik_ed25519).toBe(vec.recipient_bundle.ik_ed25519);
    expect(b.ik_mldsa65).toBe(vec.recipient_bundle.ik_mldsa65);
    expect(b.prekey.pk).toBe(vec.recipient_bundle.prekey.pk);
    expect(safetyNumber("user-webby", [b], "user-alice", [vec.sender_bundle])).toBe(vec.safety_number);
  });

  it("round-trips web to web and rejects tampering", async () => {
    const a = { ...newDevice("ua"), device_id: "da" };
    const b = { ...newDevice("ub"), device_id: "db" };
    const out = await encryptMessage(a, "conv-12345678", "secret", { db: deviceBundle(b) }, 1);
    const senders = { da: deviceBundle(a) };
    expect((await decryptMessage(b, item(out), senders)).body).toBe("secret");
    const bad = { ...item(out), header: { ...out.header, conv: "conv-other000" } };
    await expect(decryptMessage(b, bad, senders)).rejects.toBeInstanceOf(E2EError);
    await expect(decryptMessage(b, item(out), { da: deviceBundle(newDevice("ua")) })).rejects.toBeInstanceOf(E2EError);
    let rotated = b;
    for (let i = 0; i < 3; i++) rotated = rotatePrekey(rotated);
    await expect(decryptMessage(rotated, item(out), senders)).rejects.toBeInstanceOf(E2EError);
  });

  it("pads to fixed buckets", () => {
    expect(pad(new Uint8Array(1)).length).toBe(256);
    expect(Array.from(unpad(pad(new Uint8Array([1, 2, 3]))))).toEqual([1, 2, 3]);
  });

  // Writes the fixture that the Python tests open (services/tests/securemsg/ts_vector.json). Run with GEN_FIXTURE=1.
  it.runIf(process.env.GEN_FIXTURE === "1")("writes a web-made message for the Python side", async () => {
    const w = { ...newDevice("user-webby"), device_id: "dev-web" };
    const py = { ...newDevice("user-pyth"), device_id: "dev-py" };
    const out = await encryptMessage(w, "conv-fixture02", "héllo from the browser ✓ 🔐", { "dev-py": deviceBundle(py) }, 1765000001);
    const file = path.resolve(import.meta.dirname, "../../../../../services/tests/securemsg/ts_vector.json");
    writeFileSync(file, JSON.stringify({ sender_bundle: deviceBundle(w), sender_device: "dev-web", recipient_state: py, message: out,
      safety_number: safetyNumber("user-webby", [deviceBundle(w)], "user-pyth", [deviceBundle(py)]), recipient_bundle: deviceBundle(py) }, null, 1));
  });
});
