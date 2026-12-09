"use client";
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useAuth } from "@/lib/auth/AuthProvider";
import {
  exportIdentity, forgetWrappedIdentity, generateIdentity, importIdentity, loadWrappedIdentity, saveWrappedIdentity, toNonExtractable,
  type Identity, type WrappedIdentity,
} from "@/lib/vault/crypto";
import type { VaultKey } from "@/lib/api/vault";
import { fingerprint, formatFingerprint } from "@/lib/vault/fingerprint";
import { isReauthRequired, myRegisteredKey, REAUTH_TEXT, registerKey, startReauth } from "@/lib/vault/keyChange";
import { ConfirmButton } from "@/components/Confirm";
import { downloadJson } from "./download";

/** Shown with "Remove from this browser" (review R2): the key stays across sign-out unless the member removes it. */
export const REMOVE_KEY_QUESTION = "Remove your vault key from this browser? Only do this if you have it elsewhere (your key "
  + "backup file, another device or your recovery key): without it, entries locked to this key can never be opened again.";

/** Key generation, passphrase unlock, import of a backup file and export of the passphrase-wrapped key. */
export function VaultKeyPanel({ identity, onIdentity }: { identity: Identity | null; onIdentity: (id: Identity | null) => void }) {
  const { session } = useAuth();
  const userId = session?.userId ?? "anon";
  const [stored, setStored] = useState<WrappedIdentity | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const loaded = loadedFor === userId;
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [reauth, setReauth] = useState(false);
  // undefined: not loaded yet; null: no key registered for this account
  const [registered, setRegistered] = useState<VaultKey | null | undefined>(undefined);
  const [ack, setAck] = useState(false);

  useEffect(() => {
    let live = true;
    myRegisteredKey().then((r) => { if (live) setRegistered(r.key); }).catch(() => { if (live) setRegistered(undefined); });
    return () => { live = false; };
  }, [userId]);

  // The wrapped key lives in IndexedDB (sealed with this device's non-extractable key); older localStorage copies
  // are migrated and deleted by loadWrappedIdentity.
  useEffect(() => {
    let live = true;
    loadWrappedIdentity(userId)
      .then((w) => { if (live) setStored(w); })
      .catch((e: unknown) => { if (live) setErr(e instanceof Error ? e.message : "Could not read the stored key"); })
      .finally(() => { if (live) setLoadedFor(userId); });
    return () => { live = false; };
  }, [userId]);

  async function guard(fn: () => Promise<void>) {
    setBusy(true);
    setErr(null);
    setReauth(false);
    try {
      await fn();
    } catch (e) {
      if (isReauthRequired(e)) setReauth(true);
      else setErr(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const p1 = String(fd.get("pass1") ?? "");
    if (p1 !== String(fd.get("pass2") ?? "")) { setErr("Passphrases do not match"); return; }
    if (registered && !ack) { setErr("Tick the box to confirm you want to replace your vault key"); return; }
    void guard(async () => {
      const fresh = await generateIdentity();
      const w = await exportIdentity(fresh, p1);
      const id = await toNonExtractable(fresh);
      // A first key is just registered. Replacing one sends the old key's fingerprint, needs a fresh sign-in and
      // is announced to you and your connections (nothing is saved here if the server refuses).
      const latest = registered === undefined ? (await myRegisteredKey()).key : registered;
      await registerKey(id.publicKeyB64, latest);
      setRegistered({ ...(latest ?? { user_id: "", alg: "" }), public_key: id.publicKeyB64 });
      await saveWrappedIdentity(userId, w);
      setStored(w);
      onIdentity(id);
    });
  }
  function unlock(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const pass = String(new FormData(e.currentTarget).get("pass") ?? "");
    void guard(async () => onIdentity(await importIdentity(stored!, pass)));
  }
  function restore(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const file = fd.get("file");
    const pass = String(fd.get("pass") ?? "");
    void guard(async () => {
      if (!(file instanceof File) || !file.size) throw new Error("Choose your key backup file");
      const w = JSON.parse(await file.text()) as WrappedIdentity;
      const id = await importIdentity(w, pass);
      await saveWrappedIdentity(userId, w);
      setStored(w);
      onIdentity(id);
    });
  }

  function registerThis() {
    if (!identity) return;
    // Same rule as creating a key (review R9): replacing the account's key needs the acknowledgement tick.
    if (registered && !ack) { setErr("Tick the box to confirm you want to replace your vault key"); return; }
    void guard(async () => {
      await registerKey(identity.publicKeyB64, registered ?? null);
      setRegistered({ ...(registered ?? { user_id: "", alg: "" }), public_key: identity.publicKeyB64 });
    });
  }
  // The passphrase-protected key stays in this browser across sign-out (only this account can use it, with its
  // passphrase); the member can remove it here, and deleting the account removes it.
  const removeBox = stored && (
    <div className="row small">
      <span className="muted">Your key stays in this browser when you sign out.</span>
      <ConfirmButton label="Remove from this browser" question={REMOVE_KEY_QUESTION} yesLabel="Remove key"
        onConfirm={async () => {
          await forgetWrappedIdentity(userId);
          setStored(null);
          onIdentity(null);
        }} />
    </div>
  );
  const reauthBox = reauth && (
    <div role="alert" className="alert alert-error stack">
      <span>{REAUTH_TEXT}</span>
      <button type="button" className="btn btn-sm" onClick={() => void startReauth()}>Sign in again</button>
    </div>
  );

  if (identity) {
    const mismatch = registered != null && registered.public_key !== identity.publicKeyB64;
    return (
      <section className="card" aria-label="Vault key">
        <div className="spread">
          <div>
            <h2>Your vault key is unlocked</h2>
            <p className="small muted">The private key stays in this browser. Your key fingerprint (your connections can compare it):</p>
            <p><code aria-label="Your vault key fingerprint">{formatFingerprint(fingerprint(identity.publicKeyB64))}</code></p>
          </div>
          <div className="row">
            {stored && <button type="button" className="btn btn-sm" onClick={() => downloadJson("agora-vault-key.json", stored)}>Download key backup</button>}
            <Link className="btn btn-sm" href="/settings#vault-recovery">Recovery options</Link>
            <button type="button" className="btn btn-sm" onClick={() => onIdentity(null)}>Lock</button>
          </div>
        </div>
        {err && <p role="alert" className="alert alert-error">{err}</p>}
        {reauthBox}
        {removeBox}
        {mismatch && registered && (
          <div role="alert" className="alert alert-error stack" style={{ marginTop: 8 }}>
            <strong>Your account has a different vault key registered</strong>
            <span className="small">Registered key fingerprint <code>{formatFingerprint(fingerprint(registered.public_key), 8)}…</code>. New shares to you are wrapped to that key, not this browser&apos;s.
              If you did not replace it on another device, someone else may have: change your password and sign out other sessions.</span>
            <label className="row small">
              <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> Replace my registered vault key with this browser&apos;s key
            </label>
            <button type="button" className="btn btn-sm" disabled={busy || !ack} onClick={registerThis}>Register this browser&apos;s key</button>
          </div>
        )}
      </section>
    );
  }
  if (!loaded) return <section className="card" aria-label="Vault key" aria-busy="true"><p className="small muted">Loading your key…</p></section>;
  return (
    <section className="card stack" aria-label="Vault key">
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {reauthBox}
      {removeBox}
      {stored ? (
        <form onSubmit={unlock} className="stack" aria-label="Unlock vault">
          <h2>Unlock your vault</h2>
          <div className="field">
            <label htmlFor="vault-pass">Passphrase</label>
            <input id="vault-pass" name="pass" type="password" required autoComplete="current-password" />
          </div>
          <button className="btn btn-primary" disabled={busy}>{busy ? "Unlocking…" : "Unlock"}</button>
        </form>
      ) : (
        <form onSubmit={create} className="stack" aria-label="Create vault key">
          <h2>Create your vault key</h2>
          <p className="small muted">An X25519 key pair is generated in this browser. It is saved here encrypted with your passphrase; download the backup afterwards.</p>
          {registered && (
            <div className="alert alert-error stack">
              <strong>You already have a vault key</strong>
              <span className="small">Fingerprint <code>{formatFingerprint(fingerprint(registered.public_key), 8)}…</code>, made on another device or before a reset.
                If you still have it, restore it below or with your recovery key instead. A new key replaces it: entries made with the old key
                cannot be opened with the new one, your connections are told your key changed, and you may be asked to sign in again.</span>
              <label className="row small">
                <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} /> Replace my vault key
              </label>
            </div>
          )}
          <div className="field">
            <label htmlFor="vault-pass1">Passphrase (8+ characters)</label>
            <input id="vault-pass1" name="pass1" type="password" minLength={8} required autoComplete="new-password" />
          </div>
          <div className="field">
            <label htmlFor="vault-pass2">Repeat passphrase</label>
            <input id="vault-pass2" name="pass2" type="password" minLength={8} required autoComplete="new-password" />
          </div>
          <button className="btn btn-primary" disabled={busy}>{busy ? "Generating…" : "Generate key"}</button>
        </form>
      )}
      <details>
        <summary>Restore from a key backup file</summary>
        <form onSubmit={restore} className="stack" aria-label="Restore vault key" style={{ marginTop: 8 }}>
          <div className="field">
            <label htmlFor="vault-file">Key backup (.json)</label>
            <input id="vault-file" name="file" type="file" accept="application/json,.json" />
          </div>
          <div className="field">
            <label htmlFor="vault-restore-pass">Passphrase</label>
            <input id="vault-restore-pass" name="pass" type="password" required />
          </div>
          <button className="btn" disabled={busy}>Restore</button>
        </form>
      </details>
      <p className="small muted">Lost your device? <Link href="/settings#vault-recovery">Restore with your recovery key or trusted contacts</Link>.</p>
    </section>
  );
}
