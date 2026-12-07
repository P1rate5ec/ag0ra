/**
 * On-device storage for Secure-messages private material. Nothing here ever touches localStorage.
 *
 * WebCrypto cannot hold X-Wing (ML-KEM-768 + X25519), ML-DSA-65 or OpenPGP keys as CryptoKeys, so the seeds and the
 * armored (passphrase-protected) OpenPGP private key are sealed with the device's non-extractable AES-GCM key in
 * IndexedDB (src/lib/keystore). The plaintext seeds exist only in memory while the app uses them.
 */
import { deleteSecret, getSecretJson, putSecretJson } from "@/lib/keystore/keystore";
import type { DeviceState } from "./protocol";

const deviceName = (userId: string) => `securemsg/device/${userId}`;
const pgpName = (userId: string) => `securemsg/openpgp/${userId}`;

export interface StoredOpenpgpKey {
  /** Armored private key, itself encrypted with the member's passphrase by OpenPGP. */
  privateKey: string;
  publicKey: string;
}

export async function saveDeviceState(st: DeviceState): Promise<void> {
  await putSecretJson(deviceName(st.user_id), st);
}

export async function loadDeviceState(userId: string): Promise<DeviceState | null> {
  const st = await getSecretJson<DeviceState>(deviceName(userId));
  if (st && st.user_id !== userId) throw new Error("Stored device belongs to another account");
  return st;
}

export async function deleteDeviceState(userId: string): Promise<void> {
  await deleteSecret(deviceName(userId));
}

export async function saveOpenpgpKey(userId: string, key: StoredOpenpgpKey): Promise<void> {
  await putSecretJson(pgpName(userId), key);
}

export async function loadOpenpgpKey(userId: string): Promise<StoredOpenpgpKey | null> {
  return getSecretJson<StoredOpenpgpKey>(pgpName(userId));
}

export async function deleteOpenpgpKey(userId: string): Promise<void> {
  await deleteSecret(pgpName(userId));
}
