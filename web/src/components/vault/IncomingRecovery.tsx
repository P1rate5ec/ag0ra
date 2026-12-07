"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ConfirmButton } from "@/components/Confirm";
import { vaultBackup, type HeldShare, type IncomingRequest } from "@/lib/api/vaultbackup";
import { rewrapShare, safetyCode } from "@/lib/crypto/recovery";
import { importIdentity, loadWrappedIdentity } from "@/lib/vault/crypto";
import { Feedback, useAction } from "./recoveryShared";

/** For trusted contacts: whose shares I hold, and recovery requests waiting for my answer. */
export function IncomingRecovery({ userId }: { userId: string }) {
  const { err, note, run } = useAction();
  const [items, setItems] = useState<IncomingRequest[]>([]);
  const [held, setHeld] = useState<HeldShare[]>([]);

  const load = useCallback(async () => {
    const [i, h] = await Promise.all([vaultBackup.incoming(), vaultBackup.held()]);
    setItems(i);
    setHeld(h);
  }, []);
  // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the awaited fetch, not synchronously
  useEffect(() => { void load().catch(() => undefined); }, [load]);

  if (!items.length && !held.length) return null;
  return (
    <div className="stack" aria-label="Helping others recover">
      <h3>Helping others recover</h3>
      <Feedback err={err} note={note} />
      {held.length > 0 && (
        <p className="small muted">You hold a recovery piece for {held.map((h) => h.display_name || h.owner_id).join(", ")}.
          You cannot read it, and it is useless on its own.</p>
      )}
      {items.map((r) => (
        <IncomingItem key={r.id} r={r} userId={userId}
          onDone={(msg) => run(async () => { await load(); return msg; })} />
      ))}
    </div>
  );
}

function IncomingItem({ r, userId, onDone }: { r: IncomingRequest; userId: string; onDone: (msg: string) => Promise<void> }) {
  const { busy, err, run } = useAction();
  const [confirmed, setConfirmed] = useState(false);
  const name = r.display_name || r.owner_id;

  function approve(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    void run(async () => {
      const typed = String(fd.get("code") ?? "").replace(/\D/g, "");
      if (typed !== (await safetyCode(r.temp_public_key)).replace(/\D/g, "")) {
        throw new Error("The safety code does not match. Do not approve: someone else may be trying to get in.");
      }
      const w = await loadWrappedIdentity(userId);
      if (!w) throw new Error("Your vault key is not on this device. Open this on the device that has your vault.");
      const me = await importIdentity(w, String(fd.get("pass") ?? ""));
      await vaultBackup.approve(r.id, await rewrapShare(r.my_envelope, me, r.temp_public_key, r.owner_id));
      await onDone(`Thanks. Your piece was sent to ${name}'s new device.`);
    });
  }

  return (
    <article className="card stack" aria-label={`Recovery request from ${name}`}>
      <p><strong>{name}</strong> asks for help getting back into their vault (asked {new Date(r.created_at).toLocaleString()}).</p>
      <p role="note" className="alert alert-warning">Only approve after you have called {name} or met them in person and they told you
        the safety code themselves. Never approve because of a message, email or post alone: if their account was taken over,
        that could be the attacker.</p>
      {err && <Feedback err={err} note={null} />}
      <label className="check">
        <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} />
        I spoke to {name} by phone, video or in person
      </label>
      {confirmed && (
        <form onSubmit={approve} className="stack" aria-label={`Approve recovery for ${name}`}>
          <div className="field">
            <label htmlFor={`vr-code-${r.id}`}>Safety code {name} read to you</label>
            <input id={`vr-code-${r.id}`} name="code" required inputMode="numeric" autoComplete="off" />
          </div>
          <div className="field">
            <label htmlFor={`vr-mypass-${r.id}`}>Your vault passphrase</label>
            <input id={`vr-mypass-${r.id}`} name="pass" type="password" required autoComplete="current-password" />
          </div>
          <button className="btn btn-primary" disabled={busy}>{busy ? "Approving…" : "Approve"}</button>
        </form>
      )}
      <div>
        <ConfirmButton label="Decline" question={`Decline ${name}'s request?`} yesLabel="Decline"
          onConfirm={() => run(async () => { await vaultBackup.decline(r.id); await onDone("Declined."); })} />
      </div>
    </article>
  );
}
