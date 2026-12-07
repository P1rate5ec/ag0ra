"use client";
import { useEffect, useState, type FormEvent } from "react";
import { ConfirmButton } from "@/components/Confirm";
import { requests, type Connection } from "@/lib/api/requests";
import { vault } from "@/lib/api/vault";
import { vaultBackup, type RecoveryContacts, type StoredBackup } from "@/lib/api/vaultbackup";
import { keyCheck, makeShareEnvelopes, parseRecoveryKey } from "@/lib/crypto/recovery";
import { defaultThreshold } from "@/lib/crypto/shamir";
import { Feedback, isNotFound, useAction } from "./recoveryShared";

const MIN = 3;
const MAX = 5;

/**
 * Choose 3 to 5 connections. The recovery key is split here (Shamir) and each share is encrypted to that contact's
 * vault key before upload; no single contact (and not Agora) can rebuild the key.
 */
export function TrustedContacts({ backup, recoveryKey, userId }: { backup: StoredBackup | null; recoveryKey: Uint8Array | null; userId: string }) {
  const { busy, err, note, run } = useAction();
  const [current, setCurrent] = useState<RecoveryContacts | null>(null);
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [threshold, setThreshold] = useState<number | null>(null);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    let live = true;
    vaultBackup.getContacts().then((c) => { if (live) setCurrent(c); }).catch(() => { if (live) setCurrent(null); });
    requests.connections().then((c) => { if (live) setConnections(c); }).catch(() => { if (live) setConnections([]); });
    return () => { live = false; };
  }, [backup?.key_check]);

  if (!backup) return <p className="small muted">Set up a recovery key first; trusted contacts each hold a piece of it.</p>;
  const t = threshold ?? defaultThreshold(Math.max(picked.length, MIN));

  function toggle(id: string) {
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : p.length >= MAX ? p : [...p, id]));
    setThreshold(null);
  }

  function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const typed = String(new FormData(e.currentTarget).get("rkey") ?? "");
    void run(async () => {
      if (picked.length < MIN) throw new Error(`Choose at least ${MIN} people`);
      const key = recoveryKey ?? (await parseRecoveryKey(typed));
      if ((await keyCheck(key)) !== backup!.key_check) throw new Error("That recovery key does not match your backup");
      const names = new Map((connections ?? []).map((c) => [c.user_id, c.display_name]));
      const keys: { id: string; publicKeyB64: string }[] = [];
      const missing: string[] = [];
      for (const id of picked) {
        try { keys.push({ id, publicKeyB64: (await vault.getKey(id)).public_key }); } catch (ex) {
          if (!isNotFound(ex)) throw ex;
          missing.push(names.get(id) ?? id);
        }
      }
      if (missing.length) throw new Error(`These people have not set up a vault yet: ${missing.join(", ")}. Ask them to, or pick someone else.`);
      setCurrent(await vaultBackup.putContacts(t, await makeShareEnvelopes(key, userId, t, keys)));
      setEditing(false);
      setPicked([]);
      return "Trusted contacts saved. We let them know.";
    });
  }

  const has = current && current.contacts.length > 0;
  return (
    <div className="stack">
      <Feedback err={err} note={note} />
      {has && !editing ? (
        <>
          <p className="small">
            Any {current!.threshold} of these {current!.contacts.length} people can help you get back in:{" "}
            {current!.contacts.map((c) => c.display_name || c.contact_id).join(", ")}.
          </p>
          {!current!.matches_backup && <p className="alert alert-warning">These shares belong to an older recovery key. Choose your contacts again.</p>}
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => setEditing(true)}>Change trusted contacts</button>
            <ConfirmButton label="Remove trusted contacts" question="Remove all trusted contacts?" yesLabel="Remove"
              onConfirm={() => run(async () => { await vaultBackup.deleteContacts(); setCurrent(null); return "Trusted contacts removed."; })} />
          </div>
        </>
      ) : (
        <form onSubmit={save} className="stack" aria-label="Choose trusted contacts">
          <p className="small muted">Pick {MIN} to {MAX} connections you trust and can reach by phone or in person. Each gets one
            encrypted piece of your recovery key. Fewer than the number you choose below learn nothing.</p>
          {connections === null ? <p className="small muted">Loading your connections…</p> : connections.length < MIN ? (
            <p className="small">You need at least {MIN} connections to use trusted contacts.</p>
          ) : (
            <fieldset className="stack">
              <legend className="small">Trusted contacts ({picked.length} of {MAX} chosen)</legend>
              {connections.map((c) => (
                <label key={c.user_id} className="check">
                  <input type="checkbox" checked={picked.includes(c.user_id)} onChange={() => toggle(c.user_id)}
                    disabled={!picked.includes(c.user_id) && picked.length >= MAX} />
                  {c.display_name}
                </label>
              ))}
            </fieldset>
          )}
          {picked.length >= MIN && (
            <div className="field">
              <label htmlFor="vr-threshold">How many must approve</label>
              <select id="vr-threshold" value={t} onChange={(e) => setThreshold(Number(e.target.value))}>
                {Array.from({ length: picked.length - 1 }, (_, i) => i + 2).map((n) => <option key={n} value={n}>{n} of {picked.length}</option>)}
              </select>
            </div>
          )}
          {!recoveryKey && (
            <div className="field">
              <label htmlFor="vr-rkey">Your recovery key</label>
              <input id="vr-rkey" name="rkey" required autoComplete="off" spellCheck={false} />
              <span className="small muted">It is split on this device and never sent to Agora.</span>
            </div>
          )}
          <div className="row">
            <button className="btn btn-primary" disabled={busy || picked.length < MIN}>{busy ? "Saving…" : "Save trusted contacts"}</button>
            {has && <button type="button" className="btn btn-ghost" onClick={() => setEditing(false)}>Cancel</button>}
          </div>
        </form>
      )}
    </div>
  );
}
