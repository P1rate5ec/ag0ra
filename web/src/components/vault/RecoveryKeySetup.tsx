"use client";
import { useState, type FormEvent } from "react";
import { ConfirmButton } from "@/components/Confirm";
import { vaultBackup, type StoredBackup } from "@/lib/api/vaultbackup";
import { loadWrappedIdentity } from "@/lib/vault/crypto";
import {
  encryptBackup, formatRecoveryKey, generateRecoveryKey, keyGroups, revealIdentity, type RecoveryBundle,
} from "@/lib/crypto/recovery";
import { Feedback, useAction } from "./recoveryShared";

type Pending = { key: Uint8Array; text: string; bundle: RecoveryBundle; ask: number };

/**
 * Make (or replace) the recovery key. The key is generated here, shown once, and the backup is uploaded only after the
 * member types one group back. The server gets ciphertext and a key check, never the key.
 */
export function RecoveryKeySetup({ userId, backup, onChange }: {
  userId: string;
  backup: StoredBackup | null;
  onChange: (b: StoredBackup | null, key?: Uint8Array) => void;
}) {
  const { busy, err, note, run } = useAction();
  const [pending, setPending] = useState<Pending | null>(null);
  const [copied, setCopied] = useState(false);

  function start(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const pass = String(new FormData(e.currentTarget).get("pass") ?? "");
    void run(async () => {
      const w = await loadWrappedIdentity(userId);
      if (!w) throw new Error("There is no vault key on this device yet. Create one in the vault first.");
      const vault = await revealIdentity(w, pass);
      const key = generateRecoveryKey();
      const text = await formatRecoveryKey(key);
      const groups = keyGroups(text).length;
      const ask = globalThis.crypto.getRandomValues(new Uint32Array(1))[0]! % (groups - 1); // never the checksum group
      setPending({ key, text, ask, bundle: { v: 1, created: new Date().toISOString(), vault } });
      setCopied(false);
    });
  }

  function confirm(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!pending) return;
    const typed = String(new FormData(e.currentTarget).get("group") ?? "").trim().toUpperCase();
    void run(async () => {
      if (typed !== keyGroups(pending.text)[pending.ask]) throw new Error("That group does not match. Check what you saved.");
      const saved = await vaultBackup.putBackup(await encryptBackup(pending.key, userId, pending.bundle));
      onChange(saved, pending.key);
      setPending(null);
      return "Recovery key saved. Keep it somewhere safe: Agora cannot show it again or reset it.";
    });
  }

  async function copy() {
    if (!pending) return;
    try {
      await navigator.clipboard.writeText(pending.text);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  if (pending) {
    return (
      <div className="stack" aria-label="Your new recovery key">
        <Feedback err={err} note={note} />
        <p><strong>Write this down or save it in a password manager now.</strong> It is shown only once.
          Anyone with it and access to your account can open your vault.</p>
        <p className="recovery-key" data-testid="recovery-key"><code style={{ fontSize: "1.1em", wordBreak: "break-word" }}>{pending.text}</code></p>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => void copy()}>{copied ? "Copied" : "Copy"}</button>
          <button type="button" className="btn btn-sm btn-ghost" onClick={() => setPending(null)}>Cancel</button>
        </div>
        <form onSubmit={confirm} className="stack" aria-label="Confirm you saved the recovery key">
          <div className="field">
            <label htmlFor="vr-group">To confirm you saved it, type group {pending.ask + 1} (counting from the left)</label>
            <input id="vr-group" name="group" required maxLength={4} autoComplete="off" spellCheck={false} />
          </div>
          <button className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "I saved it, turn on recovery"}</button>
        </form>
      </div>
    );
  }

  return (
    <div className="stack">
      <Feedback err={err} note={note} />
      {backup ? (
        <p className="small">Recovery key backup is on (last changed {new Date(backup.updated_at).toLocaleDateString()}).
          Replacing the key makes the old one useless and clears your trusted contacts, so you would choose them again.</p>
      ) : (
        <p className="small">No recovery key yet. Without one, losing this device means losing your vault.</p>
      )}
      <form onSubmit={start} className="stack" aria-label={backup ? "Replace recovery key" : "Set up a recovery key"}>
        <div className="field">
          <label htmlFor="vr-pass">Your vault passphrase</label>
          <input id="vr-pass" name="pass" type="password" required autoComplete="current-password" />
          <span className="small muted">Needed to read your vault key on this device. It is not sent anywhere.</span>
        </div>
        <button className="btn" disabled={busy}>{busy ? "Working…" : backup ? "Replace recovery key" : "Set up a recovery key"}</button>
      </form>
      {backup && (
        <div>
          <ConfirmButton label="Turn off recovery" question="Delete the backup and your trusted contacts' shares?" yesLabel="Delete"
            onConfirm={() => run(async () => { await vaultBackup.deleteBackup(); onChange(null); return "Recovery is off."; })} />
        </div>
      )}
    </div>
  );
}
