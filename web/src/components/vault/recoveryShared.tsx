"use client";
import { useCallback, useState } from "react";
import { ApiError } from "@/lib/api/http";
import { isReauthRequired, myRegisteredKey, registerKey } from "@/lib/vault/keyChange";
import { exportIdentity, saveWrappedIdentity } from "@/lib/vault/crypto";
import { identityFromBundle, type RecoveryBundle } from "@/lib/crypto/recovery";

/** busy/error/notice state around an async action. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const run = useCallback(async (fn: () => Promise<string | void>) => {
    setBusy(true);
    setErr(null);
    setNote(null);
    try {
      const out = await fn();
      if (out) setNote(out);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, err, note, run, setErr };
}

export function Feedback({ err, note }: { err: string | null; note: string | null }) {
  return (
    <>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {note && <p role="status" className="alert">{note}</p>}
    </>
  );
}

export const isNotFound = (e: unknown) => e instanceof ApiError && e.status === 404;

/** Two "new passphrase" fields; returns the passphrase or throws. */
export function readNewPassphrase(fd: FormData): string {
  const p1 = String(fd.get("newpass1") ?? "");
  if (p1.length < 8) throw new Error("Use a passphrase of at least 8 characters");
  if (p1 !== String(fd.get("newpass2") ?? "")) throw new Error("Passphrases do not match");
  return p1;
}

export function NewPassphraseFields({ idPrefix }: { idPrefix: string }) {
  return (
    <>
      <div className="field">
        <label htmlFor={`${idPrefix}-p1`}>New passphrase for this device (8+ characters)</label>
        <input id={`${idPrefix}-p1`} name="newpass1" type="password" minLength={8} required autoComplete="new-password" />
      </div>
      <div className="field">
        <label htmlFor={`${idPrefix}-p2`}>Repeat new passphrase</label>
        <input id={`${idPrefix}-p2`} name="newpass2" type="password" minLength={8} required autoComplete="new-password" />
      </div>
    </>
  );
}

/** Put a recovered identity key back on this device, in the same storage the vault uses. */
export async function storeRecoveredIdentity(userId: string, bundle: RecoveryBundle, passphrase: string, iterations?: number): Promise<string> {
  const id = await identityFromBundle(bundle);
  const w = await exportIdentity(id, passphrase, iterations);
  await saveWrappedIdentity(userId, w);
  const { key: registered } = await myRegisteredKey();
  if (registered?.public_key !== id.publicKeyB64) {
    // A different key is registered: replacing it needs its fingerprint and a fresh sign-in, and it is announced
    // to the member and their connections (audit H8).
    try {
      await registerKey(id.publicKeyB64, registered);
    } catch (e) {
      if (!isReauthRequired(e)) throw e;
      return "Vault key restored on this device, but it is not registered yet: replacing your registered key needs a fresh sign-in. Sign in again, open the vault, unlock it with your new passphrase and choose \"Register this browser's key\".";
    }
    return "Vault key restored on this device and registered again. Entries made with a newer key on another device cannot be opened with it. Open the vault and unlock it with your new passphrase.";
  }
  return "Vault key restored on this device. Open the vault and unlock it with your new passphrase.";
}
