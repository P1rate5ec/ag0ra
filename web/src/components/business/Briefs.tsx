"use client";
import Link from "next/link";
import { useState } from "react";
import { Async } from "@/components/ui";
import { business, CATEGORY_LABEL, type Brief } from "@/lib/api/business";
import { useApi } from "@/lib/useApi";
import s from "./business.module.css";

export function BriefItem({ brief, showOrg = true, canRaise = true }: { brief: Brief; showOrg?: boolean; canRaise?: boolean }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const send = async () => {
    try {
      await business.raiseHand(brief.id, note);
      setMsg("Hand raised. They see your pen name and this note, nothing else.");
      setOpen(false);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : "Could not raise your hand");
    }
  };
  return (
    <article className={`${s.brief} ${brief.matches_my_fields ? s.match : ""}`} aria-label={brief.title}>
      <div className={s.meta}>
        {CATEGORY_LABEL[brief.category]}{brief.remote ? " · remote" : ""}
        {showOrg && brief.org && <> · <Link href={`/business/${brief.org.slug}`}>{brief.org.name}</Link>{brief.org.verified ? " ✓" : ""}</>}
      </div>
      <h3 style={{ margin: "var(--space-1) 0" }}>{brief.title}</h3>
      <p className="small" style={{ margin: 0 }}>{brief.body}</p>
      {brief.compensation && <p className="small muted" style={{ margin: "var(--space-1) 0 0" }}>{brief.compensation}</p>}
      {msg && <p className="small" role="status">{msg}</p>}
      {open ? (
        <div className="stack" style={{ marginTop: "var(--space-2)" }}>
          <div className="field">
            <label htmlFor={`note-${brief.id}`}>Note to them (optional)</label>
            <textarea id={`note-${brief.id}`} value={note} maxLength={2000} onChange={(e) => setNote(e.target.value)} />
            <span className="hint">They will see your pen name, your badges and this note. Never your real name or contact details.</span>
          </div>
          <div className="row"><button className="btn btn-primary btn-sm" onClick={send}>Raise my hand</button>
            <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>Cancel</button></div>
        </div>
      ) : (
        canRaise && !msg && brief.status === "open" && <button className="btn btn-sm" style={{ marginTop: "var(--space-2)" }} onClick={() => setOpen(true)}>Interested</button>
      )}
    </article>
  );
}

export function BriefFeed() {
  const st = useApi(() => business.briefs());
  return (
    <Async state={st} empty={(d) => d.length === 0}>
      {(items) => <div>{items.map((b) => <BriefItem key={b.id} brief={b} />)}</div>}
    </Async>
  );
}
