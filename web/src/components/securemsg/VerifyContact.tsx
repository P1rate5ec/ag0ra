"use client";
import { useEffect, useState } from "react";
import type { ContactKeys, SecureDevice } from "@/lib/securemsg/client";
import { groupFingerprint } from "@/lib/securemsg/safety";
import { StatusTag } from "@/components/ui";

/** Compare the 60-digit safety number with the other person (in person, or on a call you trust). */
export function VerifyContact({ device, userId, name, onStatus }: {
  device: SecureDevice; userId: string; name: string; onStatus?: (s: ContactKeys["status"]) => void;
}) {
  const [keys, setKeys] = useState<ContactKeys | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    device.contactKeys(userId).then((k) => { if (alive) { setKeys(k); onStatus?.(k.status); } })
      .catch((x: unknown) => alive && setErr(x instanceof Error ? x.message : "Could not load keys"));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [device, userId, tick]);

  if (err) return <p role="alert" className="alert alert-error">{err}</p>;
  if (!keys) return <p className="muted small">Loading keys…</p>;
  if (keys.status === "no_devices") return <p className="small muted">{name} has not set up secure messages yet.</p>;
  const mark = async (v: string | null) => { await device.markVerified(userId, v); setTick((t) => t + 1); };
  return (
    <section className="stack" aria-label={`Verify ${name}`}>
      {keys.status === "changed" && (
        <p role="alert" className="alert alert-error">
          {name}&rsquo;s safety number changed since you verified it. They may have added or removed a device, or someone may be
          trying to read your messages. Compare the new number with {name} before sending anything sensitive.
        </p>
      )}
      <div className="spread"><strong>Safety number with {name}</strong><StatusTag status={keys.status} /></div>
      <p className="small muted">Read these digits to each other in person or on a call you trust. If they match, nobody is in between.</p>
      <code aria-label="Safety number" style={{ display: "block", whiteSpace: "pre-wrap", fontSize: "1.05em", letterSpacing: "0.08em" }}>
        {keys.safety_number!.split(" ").reduce<string[]>((rows, d, i) => { if (i % 4 === 0) rows.push(d); else rows[rows.length - 1] += ` ${d}`; return rows; }, []).join("\n")}
      </code>
      <details>
        <summary className="small">Device fingerprints ({keys.devices.length})</summary>
        <ul className="small">{keys.devices.map((d) => <li key={d.device_id}><code>{groupFingerprint(d.fingerprint)}</code></li>)}</ul>
      </details>
      <div className="row">
        {keys.status !== "verified"
          ? <button type="button" className="btn btn-sm btn-primary" onClick={() => mark(keys.safety_number)}>The numbers match: mark verified</button>
          : <button type="button" className="btn btn-sm btn-ghost" onClick={() => mark(null)}>Clear verification</button>}
      </div>
    </section>
  );
}
