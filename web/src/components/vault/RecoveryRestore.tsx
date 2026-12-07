"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ConfirmButton } from "@/components/Confirm";
import { vaultBackup, type RecoveryRequest } from "@/lib/api/vaultbackup";
import {
  clearTempIdentity, combineShares, decryptBackup, loadTempIdentity, newTempIdentity, parseRecoveryKey, safetyCode,
} from "@/lib/crypto/recovery";
import type { Identity } from "@/lib/vault/crypto";
import { Feedback, isNotFound, NewPassphraseFields, readNewPassphrase, storeRecoveredIdentity, useAction } from "./recoveryShared";

async function fetchBackup() {
  try {
    return await vaultBackup.getBackup();
  } catch (e) {
    if (isNotFound(e)) throw new Error("There is no recovery backup for your account.");
    throw e;
  }
}

/** Lost device: restore the vault key with the recovery key, or with help from trusted contacts. */
export function RecoveryRestore({ userId, iterations }: { userId: string; iterations?: number }) {
  const { busy, err, note, run } = useAction();

  function withKey(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    void run(async () => {
      const pass = readNewPassphrase(fd);
      const key = await parseRecoveryKey(String(fd.get("rkey") ?? ""));
      const bundle = await decryptBackup(key, userId, await fetchBackup());
      return storeRecoveredIdentity(userId, bundle, pass, iterations);
    });
  }

  return (
    <div className="stack">
      <Feedback err={err} note={note} />
      <details>
        <summary>Restore with my recovery key</summary>
        <form onSubmit={withKey} className="stack" aria-label="Restore with recovery key" style={{ marginTop: 8 }}>
          <div className="field">
            <label htmlFor="vr-restore-key">Recovery key</label>
            <input id="vr-restore-key" name="rkey" required autoComplete="off" spellCheck={false} />
          </div>
          <NewPassphraseFields idPrefix="vr-restore" />
          <button className="btn" disabled={busy}>{busy ? "Restoring…" : "Restore my vault key"}</button>
        </form>
      </details>
      <details>
        <summary>Restore with help from my trusted contacts</summary>
        <SocialRecovery userId={userId} iterations={iterations} />
      </details>
    </div>
  );
}

function SocialRecovery({ userId, iterations }: { userId: string; iterations?: number }) {
  const { busy, err, note, run } = useAction();
  const [req, setReq] = useState<RecoveryRequest | null>(null);
  const [temp, setTemp] = useState<Identity | null>(null);
  const [code, setCode] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const [r, t] = await Promise.all([vaultBackup.myRequest(), loadTempIdentity(userId)]);
    setReq(r);
    const mineHere = !!(r && t && t.publicKeyB64 === r.temp_public_key);
    setTemp(mineHere ? t : null);
    setCode(mineHere ? await safetyCode(r!.temp_public_key) : null);
  }, [userId]);

  // eslint-disable-next-line react-hooks/set-state-in-effect -- state is set after the awaited fetch, not synchronously
  useEffect(() => { void refresh().catch(() => undefined); }, [refresh]);

  const open = req?.status === "open";

  function finish(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    void run(async () => {
      const pass = readNewPassphrase(fd);
      if (!req || !temp) throw new Error("This recovery request was not started on this device");
      const key = await combineShares(req.shares, temp, userId);
      const bundle = await decryptBackup(key, userId, await fetchBackup());
      const msg = await storeRecoveredIdentity(userId, bundle, pass, iterations);
      await vaultBackup.complete(req.id);
      await clearTempIdentity(userId);
      await refresh();
      return `${msg} Set up a new recovery key below, because your contacts have now seen this request.`;
    });
  }

  return (
    <div className="stack" style={{ marginTop: 8 }}>
      <Feedback err={err} note={note} />
      {!open && (
        <>
          <p className="small muted">Your trusted contacts get a notice. Each must confirm it is really you by a call or in person
            before approving. For your safety, nothing is released until 24 hours after you ask, and you get an alert
            so you can cancel if it was not you.</p>
          <div>
            <ConfirmButton label="Ask my trusted contacts" question="Start a recovery request from this device?" yesLabel="Start" danger={false}
              onConfirm={() => run(async () => {
                const t = await newTempIdentity(userId);
                await vaultBackup.createRequest(t.publicKeyB64);
                await refresh();
                return "Request sent. Tell your contacts the safety code below when they call.";
              })} />
          </div>
        </>
      )}
      {open && req && (
        <div className="stack" aria-label="Your recovery request">
          {!temp && (
            <p role="alert" className="alert alert-warning">A vault recovery request for your account is open but was not started on this
              device. If it was not you, cancel it now and change your sign-in details.</p>
          )}
          {code && <p>Safety code for your contacts: <strong data-testid="safety-code" style={{ fontSize: "1.2em" }}>{code}</strong></p>}
          <p className="small">{req.approvals} of {req.threshold} approvals.{" "}
            {req.released ? "The waiting period is over." : `Shares are released after ${new Date(req.release_at).toLocaleString()}.`}{" "}
            The request ends {new Date(req.expires_at).toLocaleDateString()}.</p>
          <ul className="small">
            {req.contacts.map((c) => <li key={c.contact_id}>{c.display_name || c.contact_id}: {c.state}</li>)}
          </ul>
          {req.released && temp && req.approvals >= req.threshold && (
            <form onSubmit={finish} className="stack" aria-label="Finish recovery">
              <NewPassphraseFields idPrefix="vr-social" />
              <button className="btn btn-primary" disabled={busy}>{busy ? "Recovering…" : "Finish recovery"}</button>
            </form>
          )}
          <div className="row">
            <button type="button" className="btn btn-sm" onClick={() => void run(async () => { await refresh(); })}>Refresh</button>
            <ConfirmButton label="Cancel request" question="Cancel this recovery request?" yesLabel="Cancel request"
              onConfirm={() => run(async () => {
                await vaultBackup.cancel(req.id);
                if (temp) await clearTempIdentity(userId);
                await refresh();
                return "Recovery request cancelled.";
              })} />
          </div>
        </div>
      )}
    </div>
  );
}
