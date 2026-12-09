"use client";
import { useState } from "react";
import { byoagent } from "@/lib/api";
import type { ConsentRequest } from "@/lib/api/byoagent";

/** What the member sees when an AI app asks to connect. `go` navigates back to the app (swappable in tests). */
export function Consent({ req, go = (url: string) => window.location.assign(url) }: { req: ConsentRequest; go?: (url: string) => void }) {
  const [chosen, setChosen] = useState<Set<string>>(new Set(req.scopes.map((s) => s.scope)));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const toggle = (scope: string, on: boolean) => {
    const next = new Set(chosen);
    if (on) next.add(scope); else next.delete(scope);
    setChosen(next);
  };
  async function decide(approve: boolean) {
    setBusy(true);
    setError(null);
    try {
      const out = approve ? await byoagent.approve(req.request_id, [...chosen]) : await byoagent.deny(req.request_id);
      go(out.redirect_to);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong");
      setBusy(false);
    }
  }
  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); void decide(true); }}>
      <h1>Connect <span>{req.client_name}</span>{req.verified ? null : <> <span className="badge">unverified app</span></>} to Agora?</h1>
      {(req.warnings ?? []).map((w) => (
        <p key={w.code} role="alert" className={`alert ${w.code === "new_app" ? "" : "alert-error "}small`}>{w.text}</p>
      ))}
      <p className="muted">
        {req.client_name} will act for you as an AI agent. Everything it does is labelled as AI and logged, and it can never send
        requests, pay, vote or sign for you.
      </p>
      <p className="small">
        After you choose, you go back to <strong>{req.redirect_host}</strong>
        {req.client_host ? <> (app identified by <strong>{req.client_host}</strong>)</> : <> (app id <code>{req.client_id}</code>, not verified)</>}.
      </p>
      {req.loopback && (
        <p role="alert" className="alert alert-error small">
          This app runs on your own computer. Only continue if you just started connecting it yourself.
        </p>
      )}
      <fieldset className="stack">
        <legend>It may</legend>
        {[...req.scopes, ...req.optional_scopes].map((s) => (
          <label key={s.scope} className="check">
            <input type="checkbox" checked={chosen.has(s.scope)} onChange={(e) => toggle(s.scope, e.target.checked)} />
            <span>{s.text}</span>
          </label>
        ))}
      </fieldset>
      {error && <p role="alert" className="alert alert-error">{error}</p>}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || chosen.size === 0}>Allow</button>
        <button className="btn" type="button" disabled={busy} onClick={() => void decide(false)}>Cancel</button>
      </div>
      <p className="small muted">You can disconnect it any time under Connect your AI.</p>
    </form>
  );
}
