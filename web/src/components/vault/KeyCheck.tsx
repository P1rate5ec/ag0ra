"use client";
import { useEffect, useState } from "react";
import { vault } from "@/lib/api";
import type { KeyFingerprint } from "@/lib/api/vault";
import { fingerprint, formatFingerprint, safetyNumber } from "@/lib/vault/fingerprint";

/** What the share form needs to know about the recipient's key. `fingerprint` is computed in this browser. */
export interface KeyState {
  publicKey: string;
  fingerprint: string;
  /** Needs an explicit confirmation before sharing: the key changed recently or since I verified it. */
  needsAck: boolean;
  /** The server's reported fingerprint does not match the key it handed out: never share. */
  inconsistent: boolean;
}

/**
 * Safety number and verification for one contact's vault key. The number is computed here from my key and the
 * key the server returned; the contact sees the same number on their device. Compare it by call or in person.
 */
export function KeyCheck({ userId, name, myPublicKey, onState }: { userId: string; name: string; myPublicKey: string; onState: (s: KeyState | null) => void }) {
  const [tick, setTick] = useState(0);
  const key = `${userId}:${tick}`;
  const [res, setRes] = useState<{ key: string; info?: KeyFingerprint; err?: string } | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    vault.fingerprint(userId)
      .then((f) => {
        if (!live) return;
        setRes({ key, info: f });
        const local = fingerprint(f.public_key);
        const changed = f.status === "changed" || (!!f.verified_fingerprint && f.verified_fingerprint !== local);
        onState({ publicKey: f.public_key, fingerprint: local, needsAck: changed || !!f.recently_changed,
          inconsistent: !!f.fingerprint && f.fingerprint !== local });
      })
      .catch(() => {
        if (!live) return;
        setRes({ key, err: `${name} has not set up a vault key yet.` });
        onState(null);
      });
    return () => { live = false; };
    // onState is a state setter from the parent; name only changes with userId
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const cur = res?.key === key ? res : null;
  const info = cur?.info ?? null;
  const err = cur?.err ?? saveErr;
  if (err) return <p className="small muted">{err}</p>;
  if (!info) return <p className="small muted">Checking {name}&apos;s key…</p>;
  const local = fingerprint(info.public_key);
  const changed = info.status === "changed" || (!!info.verified_fingerprint && info.verified_fingerprint !== local);
  const verified = !changed && info.verified_fingerprint === local;
  async function markVerified() {
    try {
      await vault.verifyKey(userId, local);
      setTick((t) => t + 1);
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : "Could not save");
    }
  }
  return (
    <div className="stack" style={{ gap: 6 }} aria-label={`${name}'s vault key`}>
      {info.fingerprint && info.fingerprint !== local && (
        <p role="alert" className="alert alert-error">The key Agora sent for {name} does not match its reported fingerprint. Do not share; tell support.</p>
      )}
      {changed && (
        <p role="alert" className="alert alert-error">
          <strong>{name}&apos;s vault key changed since you verified it.</strong> Before you share, call them or meet and compare the safety number below.
          If they did not change their key, do not share.
        </p>
      )}
      {!changed && info.recently_changed && (
        <p role="alert" className="alert alert-warning">{name} changed their vault key {info.changed_at ? `on ${new Date(info.changed_at).toLocaleDateString()}` : "recently"}. Compare the safety number with them before sharing.</p>
      )}
      <div className="small">
        Safety number with {name}{verified ? " (verified)" : ""}:
        <div><code aria-label="Safety number">{safetyNumber(myPublicKey, info.public_key)}</code></div>
        <div className="muted">Their key fingerprint <code>{formatFingerprint(local, 8)}…</code>. They see the same safety number on their device.</div>
      </div>
      {!verified && <button type="button" className="btn btn-sm" onClick={() => void markVerified()}>We compared it: mark as verified</button>}
    </div>
  );
}
