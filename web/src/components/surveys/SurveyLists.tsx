"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { REJECT_LABELS, REJECT_REASONS, money, surveys, type OwnedSurvey, type QueueItem } from "@/lib/api/surveys";
import { useApi } from "@/lib/useApi";
import { Async, EmptyState, StatusTag } from "@/components/ui";

/** Opt-in switch and the surveys I can answer now. */
export function AnswerTab() {
  const prefs = useApi(() => surveys.prefs(), []);
  const list = useApi(() => surveys.available(), []);
  const [err, setErr] = useState<string | null>(null);
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    try {
      prefs.setData(await surveys.setPrefs({
        opted_in: fd.get("opted_in") === "on", show_sponsored: fd.get("show_sponsored") === "on",
        interests: String(fd.get("interests") ?? "").split(",").map((x) => x.trim()).filter(Boolean),
      }));
      list.reload();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not save");
    }
  }
  return (
    <div className="stack">
      <Async state={prefs}>
        {(p) => (
          <form className="card stack" onSubmit={save} aria-label="Survey preferences" key={JSON.stringify(p)}>
            <label className="check"><input type="checkbox" name="opted_in" defaultChecked={p.opted_in} /> Show me Agora-wide surveys I could answer</label>
            <label className="check"><input type="checkbox" name="show_sponsored" defaultChecked={p.show_sponsored} /> Include sponsored surveys</label>
            <div className="field"><label htmlFor="sv-int">Extra interests for matching (comma separated)</label>
              <input id="sv-int" name="interests" type="text" defaultValue={p.interests.join(", ")} /></div>
            <p className="small muted">Matching happens on Agora&rsquo;s side for you only; survey owners never learn who was shown their survey. Polls in your own groups always show here.</p>
            {err && <p role="alert" className="alert alert-error">{err}</p>}
            <div><button className="btn btn-sm">Save</button></div>
          </form>
        )}
      </Async>
      <Async state={list}>
        {(rows) => rows.length === 0 ? <EmptyState k="answer" text="No surveys for you right now." /> : (
          <ul className="stack" style={{ listStyle: "none", padding: 0 }} aria-label="Surveys you can answer">
            {rows.map((s) => (
              <li key={s.id} className="card">
                <div className="spread">
                  <div>
                    <h3><Link href={`/surveys/${encodeURIComponent(s.id)}/take`}>{s.title}</Link></h3>
                    <p className="small muted">By {s.by} · {s.questions} question{s.questions === 1 ? "" : "s"}{s.closes_at ? ` · closes ${new Date(s.closes_at).toLocaleDateString()}` : ""}</p>
                  </div>
                  <div className="row">
                    {s.label && <span className="tag tag-accent">{s.label}</span>}
                    <span className="tag">{s.audience === "group" ? "Group poll" : "Agora-wide"}</span>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Async>
    </div>
  );
}

export function paymentLabel(s: OwnedSurvey): string {
  if (s.audience === "group") return "Free (group poll)";
  if (s.paid) return `Paid ${money(s.price_minor, s.currency)}`;
  if (s.review_status === "rejected") return "Refunded";
  return "Not paid yet";
}

export function MySurveys() {
  const list = useApi(() => surveys.mine(), []);
  return (
    <Async state={list}>
      {(rows) => rows.length === 0 ? <EmptyState k="question" text="You have not made a survey yet." /> : (
        <ul className="stack" style={{ listStyle: "none", padding: 0 }} aria-label="My surveys">
          {rows.map((s) => (
            <li key={s.id} className="card">
              <div className="spread">
                <div>
                  <h3><Link href={`/surveys/${encodeURIComponent(s.id)}`}>{s.title || "Untitled draft"}</Link></h3>
                  <p className="small muted">{s.audience === "group" ? "Group poll" : s.sponsored ? `Sponsored by ${s.sponsor_name}` : "Agora-wide survey"} · {s.questions.length} questions · {paymentLabel(s)}</p>
                </div>
                <StatusTag status={s.status} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Async>
  );
}

function ReviewCard({ item, onDone }: { item: QueueItem; onDone: () => void }) {
  const [rejecting, setRejecting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function decide(decision: "approve" | "reject", reason = "", note = "") {
    try {
      await surveys.review(item.id, decision, reason, note);
      onDone();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not record the decision");
    }
  }
  function reject(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    void decide("reject", String(fd.get("reason")), String(fd.get("note") ?? ""));
  }
  return (
    <li className="card stack">
      <div className="spread"><h3>{item.title}</h3><span className="tag tag-accent">Sponsored by {item.sponsor_name}</span></div>
      {item.description && <p>{item.description}</p>}
      <ol className="small">{item.questions.map((q) => <li key={q.id}>{q.text}{q.options ? ` (${q.options.join(" / ")})` : ""}</li>)}</ol>
      <details><summary className="small">Consent text and targeting</summary>
        <p className="small" style={{ whiteSpace: "pre-wrap" }}>{item.consent_text}</p>
        <p className="small muted">Fields: {(item.targeting.fields ?? []).join(", ") || "any"} · Topics: {(item.targeting.topics ?? []).join(", ") || "any"}</p>
      </details>
      <p className="notice" role="note">{item.policy} Unpopular, offensive or controversial views are not a reason to refuse.</p>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {rejecting ? (
        <form className="stack" onSubmit={reject} aria-label="Refuse ad">
          <div className="field"><label htmlFor={`rr-${item.id}`}>Reason</label>
            <select id={`rr-${item.id}`} name="reason">{REJECT_REASONS.map((r) => <option key={r} value={r}>{REJECT_LABELS[r]}</option>)}</select></div>
          <div className="field"><label htmlFor={`rn-${item.id}`}>What in the ad breaks the rule (sent to the owner)</label>
            <textarea id={`rn-${item.id}`} name="note" minLength={10} maxLength={2000} required /></div>
          <div className="row"><button className="btn btn-danger btn-sm">Refuse and refund</button><button type="button" className="btn btn-sm btn-ghost" onClick={() => setRejecting(false)}>Cancel</button></div>
        </form>
      ) : (
        <div className="row">
          <button type="button" className="btn btn-primary btn-sm" onClick={() => decide("approve")}>Approve</button>
          <button type="button" className="btn btn-sm" onClick={() => setRejecting(true)}>Refuse…</button>
        </div>
      )}
    </li>
  );
}

/** Moderators: sponsored surveys waiting for review. */
export function ReviewQueue() {
  const q = useApi(() => surveys.queue(), []);
  return (
    <Async state={q}>
      {(rows) => rows.length === 0 ? <EmptyState k="judge" text="No sponsored surveys are waiting for review." /> : (
        <ul className="stack" style={{ listStyle: "none", padding: 0 }} aria-label="Review queue">
          {rows.map((it) => <ReviewCard key={it.id} item={it} onDone={q.reload} />)}
        </ul>
      )}
    </Async>
  );
}
