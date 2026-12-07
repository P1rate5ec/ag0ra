"use client";
import { useState } from "react";
import { anomaly, type AnomalyMatch } from "@/lib/api/anomaly";
import { useApi } from "@/lib/useApi";
import { EmptyState, StatusTag } from "@/components/ui";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");
const persona = (m: AnomalyMatch) => {
  const p = m.introduction?.persona;
  return typeof p === "string" ? p : p?.name ?? m.introduction?.handle ?? "someone";
};

function MatchItem({ m, onDone }: { m: AnomalyMatch; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const run = (fn: () => Promise<unknown>, after?: () => void) => () => {
    setErr(null);
    fn().then(() => { after?.(); onDone(); }).catch((e) => setErr(msg(e)));
  };
  return (
    <li className="stack">
      <div><strong>{m.message}</strong>
        <div className="row small muted"><StatusTag status={m.status} label={`status: ${m.status}`} />
          {m.my_consent !== null && <span className="tag">your answer: {m.my_consent ? "yes" : "no"}</span>}</div></div>
      {m.status === "introduced" && <p className="small">You both agreed to be introduced. Their pen name: {persona(m)}.</p>}
      <div className="row">
        {m.status === "pending" && m.my_consent !== true && (
          <button type="button" className="btn btn-sm" onClick={run(() => anomaly.consent(m.match_id, true))}>Yes, introduce us</button>)}
        {m.status === "pending" && m.my_consent !== false && (
          <button type="button" className="btn btn-sm" onClick={run(() => anomaly.consent(m.match_id, false))}>No thanks</button>)}
        {m.status === "introduced" && !sent && (
          <button type="button" className="btn btn-sm btn-primary" onClick={run(() => anomaly.connect(m.match_id), () => setSent(true))}>Send a connect request</button>)}
        {sent && <span role="status" className="small">Connect request sent.</span>}
      </div>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
    </li>
  );
}

export function AnomalyMatches() {
  const state = useApi(() => anomaly.matches());
  if (state.error) return <p role="alert" className="alert alert-error">{state.error}</p>;
  if (state.loading || !state.data) return <p className="muted" aria-live="polite">Loading…</p>;
  if (state.data.length === 0) return <EmptyState />;
  return (
    <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
      {state.data.map((m) => <MatchItem key={m.match_id} m={m} onDone={state.reload} />)}
    </ul>
  );
}
