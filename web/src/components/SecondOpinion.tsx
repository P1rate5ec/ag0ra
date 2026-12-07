"use client";
import { useState, type FormEvent } from "react";
import { secondopinion } from "@/lib/api/secondopinion";

/** Reusable "Get a second opinion" button + dialog: escalates a question to a vetted human expert. */
export function SecondOpinionButton({ contextKind, contextId, groupId }: { contextKind: string; contextId?: string; groupId?: string }) {
  const [open, setOpen] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const minutes = Number(fd.get("deadline") || 0);
    try {
      await secondopinion.escalate({
        question: String(fd.get("question")), context_kind: contextKind, context_id: contextId, group_id: groupId,
        deadline_minutes: minutes || undefined, confidential: fd.get("confidential") === "on", max_price_minor: 0,
      });
      setMsg({ ok: true, text: "Sent. A vetted expert will be invited; you will be notified of the answer." });
    } catch (x) {
      setMsg({ ok: false, text: x instanceof Error ? x.message : "Could not send" });
    }
  }
  return (
    <>
      <button type="button" className="btn btn-sm" onClick={() => { setOpen(true); setMsg(null); }}>Get a second opinion</button>
      {open && (
        <div role="dialog" aria-modal="true" aria-label="Get a second opinion" className="card stack" style={{ position: "fixed", inset: "10% 0 auto 0", margin: "0 auto", maxWidth: 520, zIndex: 50 }}>
          <h2>Get a second opinion</h2>
          <p className="small muted">A human expert (not an AI) reviews your question. Free in this version; paid escalations are off until legal review.</p>
          <form onSubmit={submit} className="stack">
            <div className="field"><label htmlFor="so-q">Your question</label><textarea id="so-q" name="question" required maxLength={8000} /></div>
            <div className="field"><label htmlFor="so-d">Answer needed within (minutes, optional)</label><input id="so-d" name="deadline" type="number" min={5} /></div>
            <label className="check"><input type="checkbox" name="confidential" defaultChecked /> Keep it confidential</label>
            <div className="row">
              <button className="btn btn-primary">Send</button>
              <button type="button" className="btn" onClick={() => setOpen(false)}>Close</button>
            </div>
            {msg && <p role={msg.ok ? "status" : "alert"} className={msg.ok ? "small" : "small alert-error"}>{msg.text}</p>}
          </form>
        </div>
      )}
    </>
  );
}
