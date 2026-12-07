"use client";
import { useEffect, useState, type FormEvent } from "react";
import { tools, toItems } from "@/lib/api/tools";
import { useApi } from "@/lib/useApi";
import { StatusTag } from "@/components/ui";
import { ConfirmButton } from "@/components/Confirm";

interface Opened {
  assignment_id: string;
  title: string;
  text: string;
  window_seconds: number;
  questions: Record<string, string>;
  notice?: string;
}

/** Cold Read invitations: open once, read for 60 seconds, then the text disappears and the four questions appear. */
export function ColdReadInvitations() {
  const inv = useApi(() => tools.get("/coldread/invitations").then(toItems), []);
  const [opened, setOpened] = useState<Opened | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function open(id: string) {
    setErr(null);
    try {
      setOpened((await tools.send("POST", `/coldread/reads/${encodeURIComponent(id)}/open`, { ack_confidentiality: true })) as Opened);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Could not open");
    }
  }
  return (
    <section className="card" aria-label="Invitations to read">
      <h2>Invitations to read</h2>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {opened ? <Reader read={opened} onDone={() => { setOpened(null); inv.reload(); }} />
        : inv.error ? <p role="alert" className="alert alert-error">{inv.error}</p>
        : inv.loading || !inv.data ? <p className="muted">Loading…</p>
        : inv.data.length === 0 ? <p className="muted">No invitations right now. Volunteer below to get some.</p>
        : inv.data.map((a) => (
          <div key={String(a.assignment_id)} className="spread">
            <span>Cold read <StatusTag status={String(a.status)} /></span>
            {a.status === "invited" && <ConfirmButton label="Open (60 seconds)" danger={false} className="btn-sm btn-primary" yesLabel="Open it" question="You will see an unpublished abstract once, for 60 seconds, in confidence. Continue?" onConfirm={() => open(String(a.assignment_id))} />}
            {a.status === "opened" && a.questions != null && (  // already read (e.g. before a reload): only the questions come back
              <button className="btn btn-sm btn-primary" onClick={() => setOpened({ assignment_id: String(a.assignment_id), title: "", text: "",
                window_seconds: 0, questions: a.questions as Record<string, string> })}>Answer from memory</button>
            )}
          </div>
        ))}
    </section>
  );
}

export function Reader({ read, onDone, now = () => Date.now() }: { read: Opened; onDone: () => void; now?: () => number }) {
  const [start] = useState(now);
  const [left, setLeft] = useState(read.window_seconds);  // 0 = straight to the questions
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => {
    const t = setInterval(() => setLeft(Math.max(0, read.window_seconds - Math.floor((now() - start) / 1000))), 250);
    return () => clearInterval(t);
  }, [read.window_seconds, start, now]);
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const body = Object.fromEntries(Object.keys(read.questions).map((k) => [k, String(fd.get(k) ?? "")]));
    try {
      await tools.send("POST", `/coldread/reads/${encodeURIComponent(read.assignment_id)}/answer`, body);
      setMsg("Thanks. Your read was sent to the author.");
      setTimeout(onDone, 1500);
    } catch (x) {
      setMsg(x instanceof Error ? x.message : "Could not send");
    }
  }
  if (left > 0) {
    return (
      <div className="stack" aria-live="polite" onCopy={(e) => e.preventDefault()} style={{ userSelect: "none" }}>
        <div className="spread">
          <strong>{read.title}</strong>
          <span className="tag tag-accent" role="timer" aria-label={`${left} seconds left`}>{left}s</span>
        </div>
        <div className="progress"><div style={{ width: `${(left / read.window_seconds) * 100}%` }} /></div>
        <p>{read.text}</p>
        <p className="small muted">{read.notice ?? "Confidential. Shown once."}</p>
      </div>
    );
  }
  return (
    <form onSubmit={submit} className="stack" aria-label="What did you take away?">
      <p className="small muted">Time is up: the text is gone. Answer from memory, in your own words.</p>
      {Object.entries(read.questions).map(([k, q]) => (
        <div key={k} className="field"><label htmlFor={`cr-${k}`}>{q}</label><textarea id={`cr-${k}`} name={k} required minLength={3} maxLength={2000} /></div>
      ))}
      <button className="btn btn-primary">Send my read</button>
      {msg && <p role="status" className="small">{msg}</p>}
    </form>
  );
}
