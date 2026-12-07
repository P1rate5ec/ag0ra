"use client";
import { useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useAuth } from "@/lib/auth/AuthProvider";
import { vault } from "@/lib/api";
import {
  exportIdentity, generateIdentity, importIdentity, loadWrappedIdentity, saveWrappedIdentity, toNonExtractable,
  type Identity, type WrappedIdentity,
} from "@/lib/vault/crypto";
import { downloadJson } from "./download";

/** Key generation, passphrase unlock, import of a backup file and export of the passphrase-wrapped key. */
export function VaultKeyPanel({ identity, onIdentity }: { identity: Identity | null; onIdentity: (id: Identity | null) => void }) {
  const { session } = useAuth();
  const userId = session?.userId ?? "anon";
  const [stored, setStored] = useState<WrappedIdentity | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  const loaded = loadedFor === userId;
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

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
    try {
      await fn();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function create(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const p1 = String(fd.get("pass1") ?? "");
    if (p1 !== String(fd.get("pass2") ?? "")) { setErr("Passphrases do not match"); return; }
    void guard(async () => {
      const fresh = await generateIdentity();
      const w = await exportIdentity(fresh, p1);
      const id = await toNonExtractable(fresh);
      await vault.putMyKey(id.publicKeyB64);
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

  if (identity) {
    return (
      <section className="card" aria-label="Vault key">
        <div className="spread">
          <div>
            <h2>Your vault key is unlocked</h2>
            <p className="small muted">Public key <code>{identity.publicKeyB64.slice(0, 16)}…</code>. The private key stays in this browser.</p>
          </div>
          <div className="row">
            {stored && <button type="button" className="btn btn-sm" onClick={() => downloadJson("agora-vault-key.json", stored)}>Download key backup</button>}
            <Link className="btn btn-sm" href="/settings#vault-recovery">Recovery options</Link>
            <button type="button" className="btn btn-sm" onClick={() => onIdentity(null)}>Lock</button>
          </div>
        </div>
      </section>
    );
  }
  if (!loaded) return <section className="card" aria-label="Vault key" aria-busy="true"><p className="small muted">Loading your key…</p></section>;
  return (
    <section className="card stack" aria-label="Vault key">
      {err && <p role="alert" className="alert alert-error">{err}</p>}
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
