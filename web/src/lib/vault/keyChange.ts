/** Helpers for the guarded vault key replacement (audit H8; services/agora/modules/vault/keys.py). */
import { ApiError } from "@/lib/api/http";
import { account, vault } from "@/lib/api";
import type { KeyErrorDetail, VaultKey } from "@/lib/api/vault";
import { startFreshSignIn } from "@/lib/auth/stepUp";
import { fingerprint } from "./fingerprint";

/** The server wants a sign-in within the last few minutes before it replaces a key. */
export function isReauthRequired(e: unknown): boolean {
  return e instanceof ApiError && e.status === 401 && (e.detail as KeyErrorDetail | undefined)?.code === "reauth_required";
}

/** Send the member to Keycloak to type their credentials again (max_age=0 forces a fresh sign-in). */
export async function startReauth(): Promise<void> {
  await startFreshSignIn();
}

/** The key the server has for `userId`, or null when none is registered. */
export async function registeredKey(userId: string): Promise<VaultKey | null> {
  try {
    return await vault.getKey(userId);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return null;
    throw e;
  }
}

/** My Agora user id (the sign-in session holds the identity provider's id, which differs) and my registered key. */
export async function myRegisteredKey(): Promise<{ userId: string; key: VaultKey | null }> {
  const userId = (await account.me()).user_id;
  return { userId, key: await registeredKey(userId) };
}

/** Register `publicKeyB64`, replacing `current` (the key the server returned) if there is one. */
export async function registerKey(publicKeyB64: string, current: VaultKey | null): Promise<void> {
  if (current && current.public_key === publicKeyB64) return;
  await vault.putMyKey(publicKeyB64, current ? fingerprint(current.public_key) : undefined);
}

export const REAUTH_TEXT = "For your safety, replacing your vault key needs a fresh sign-in (within the last 5 minutes). Sign in again, then come back to the vault.";
