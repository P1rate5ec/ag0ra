"use client";
import { useState } from "react";
import { Async, StatusTag, timeAgo } from "@/components/ui";
import { Glyph } from "@/components/Glyph";
import { useApi } from "@/lib/useApi";
import {
  ACTION_LABELS, APPEAL_LABELS, OUTCOME_LABELS, REASON_LABELS, REPORT_STATUS_LABELS, safety, type MyAction, type MyReport,
} from "@/lib/api/safety";

const CONTENT_LABELS: Record<string, string> = {
  chat_message: "A chat message", feed_status: "A post in the feed", group: "A group", other: "Something you shared",
};

/** Account standing: moderator actions against you (with appeals) and the reports you made. */
export function AccountStatus() {
  const actions = useApi(() => safety.myActions());
  const reports = useApi(() => safety.myReports());
  return (
    <div className="stack">
      <section className="card stack" aria-labelledby="standing-h">
        <h2 id="standing-h" className="gh"><Glyph k="protect" />Your standing</h2>
        <Async state={actions}>{(list) => list.length === 0
          ? <p role="status">Your account is in good standing. No moderator has acted on it.</p>
          : (
            <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {list.map((a) => <ActionItem key={a.id} a={a} onChange={(n) => actions.setData(list.map((x) => (x.id === n.id ? n : x)))} />)}
            </ul>
          )}</Async>
      </section>
      <section className="card stack" aria-labelledby="myreports-h">
        <h2 id="myreports-h" className="gh"><Glyph k="report" />Reports you made</h2>
        <p className="small muted" style={{ margin: 0 }}>You see what happened, never who reviewed it.</p>
        <Async state={reports}>{(list) => list.length === 0
          ? <p className="small muted">You haven&apos;t reported anything.</p>
          : (
            <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {list.map((r) => <ReportItem key={r.id} r={r} />)}
            </ul>
          )}</Async>
      </section>
    </div>
  );
}

function ActionItem({ a, onChange }: { a: MyAction; onChange: (a: MyAction) => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    try {
      const ap = await safety.appeal(a.id, text);
      onChange({ ...a, appeal: { id: ap.id, status: ap.status, decision_note: "" } });
      setOpen(false);
      setMsg("Appeal sent. A different moderator will review it.");
    } catch (err) {
      setMsg(err instanceof Error ? err.message : "Could not send the appeal.");
    }
  }
  const tid = `appeal-${a.id}`;
  return (
    <li className="card stack" aria-label={ACTION_LABELS[a.kind] ?? a.kind}>
      <div className="spread">
        <strong>{ACTION_LABELS[a.kind] ?? a.kind}</strong>
        <span className="small muted">{timeAgo(a.created_at)}</span>
      </div>
      <p className="small" style={{ margin: 0 }}>Reason: {REASON_LABELS[a.reason_category] ?? a.reason_category}</p>
      {a.content && <p className="small" style={{ margin: 0 }}>Affected: {CONTENT_LABELS[a.content.kind] ?? "Your content"}</p>}
      {a.reason && <p className="small muted" style={{ margin: 0 }}>Note from moderators: {a.reason}</p>}
      {a.appeal ? (
        <div className="row">
          <StatusTag status={a.appeal.status === "open" ? "pending" : a.appeal.status === "overturned" ? "accepted" : "declined"}
            label={APPEAL_LABELS[a.appeal.status]} />
          {a.appeal.decision_note && <span className="small muted">{a.appeal.decision_note}</span>}
        </div>
      ) : open ? (
        <form className="stack" onSubmit={submit} aria-label="Appeal this decision">
          <div className="field">
            <label htmlFor={tid}>Why should this be reconsidered? (optional)</label>
            <textarea id={tid} value={text} maxLength={4000} onChange={(e) => setText(e.target.value)} />
          </div>
          <div className="row">
            <button type="submit" className="btn btn-sm btn-primary">Send appeal</button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </form>
      ) : (
        <div className="row"><button type="button" className="btn btn-sm" onClick={() => setOpen(true)}>Appeal</button>
          <span className="small muted">You can appeal each decision once.</span></div>
      )}
      <p role="status" className="small muted" style={{ margin: 0 }}>{msg}</p>
    </li>
  );
}

function ReportItem({ r }: { r: MyReport }) {
  return (
    <li className="spread">
      <span>
        {REASON_LABELS[r.reason] ?? r.reason} <span className="small muted">· {timeAgo(r.created_at)}</span>
        {r.outcome && <span className="small"> · {OUTCOME_LABELS[r.outcome]}</span>}
      </span>
      <StatusTag status={r.status === "resolved" ? "resolved" : "pending"} label={REPORT_STATUS_LABELS[r.status] ?? r.status} />
    </li>
  );
}
