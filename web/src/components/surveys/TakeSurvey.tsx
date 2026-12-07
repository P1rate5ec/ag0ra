"use client";
import { useState, type FormEvent } from "react";
import { surveys, type AnswerValue, type PublicSurvey, type Question } from "@/lib/api/surveys";
import { useApi } from "@/lib/useApi";
import { EmptyState, timeAgo } from "@/components/ui";
import { AskButton } from "@/components/Confirm";

function Input({ q, value, onChange }: { q: Question; value: AnswerValue | undefined; onChange: (v: AnswerValue | undefined) => void }) {
  const id = `ans-${q.id}`;
  if (q.type === "single" || q.type === "attention") {
    return (
      <div role="radiogroup" aria-labelledby={`${id}-l`} className="stack">
        {q.options!.map((o) => (
          <label key={o} className="check"><input type="radio" name={id} checked={value === o} onChange={() => onChange(o)} /> {o}</label>
        ))}
      </div>
    );
  }
  if (q.type === "multi") {
    const cur = Array.isArray(value) ? value : [];
    return (
      <div role="group" aria-labelledby={`${id}-l`} className="stack">
        {q.options!.map((o) => (
          <label key={o} className="check"><input type="checkbox" checked={cur.includes(o)} onChange={(e) => onChange(e.target.checked ? [...cur, o] : cur.filter((x) => x !== o))} /> {o}</label>
        ))}
      </div>
    );
  }
  if (q.type === "scale") {
    const steps = Array.from({ length: (q.max ?? 5) - (q.min ?? 1) + 1 }, (_, i) => (q.min ?? 1) + i);
    return (
      <div role="radiogroup" aria-labelledby={`${id}-l`} className="row">
        {q.labels?.[0] && <span className="small muted">{q.labels[0]}</span>}
        {steps.map((s) => <label key={s} className="check"><input type="radio" name={id} checked={value === s} onChange={() => onChange(s)} /> {s}</label>)}
        {q.labels?.[1] && <span className="small muted">{q.labels[1]}</span>}
      </div>
    );
  }
  if (q.type === "number") {
    return <input id={id} aria-labelledby={`${id}-l`} type="number" min={q.min ?? undefined} max={q.max ?? undefined} step="any"
      value={typeof value === "number" ? value : ""} onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} />;
  }
  return <textarea id={id} aria-labelledby={`${id}-l`} maxLength={2000} rows={3} value={typeof value === "string" ? value : ""} onChange={(e) => onChange(e.target.value)} />;
}

function Discussion({ id }: { id: string }) {
  const list = useApi(() => surveys.comments(id), [id]);
  const [counts, setCounts] = useState<{ likes: number; dislikes: number } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function add(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const text = String(new FormData(form).get("text") ?? "").trim();
    if (!text) return;
    try {
      await surveys.comment(id, text);
      form.reset();
      list.reload();
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not post");
    }
  }
  async function react(v: "like" | "dislike") {
    try { setCounts(await surveys.react(id, v)); } catch (x) { setErr(x instanceof Error ? x.message : "Could not react"); }
  }
  return (
    <section className="card stack" aria-label="Discussion">
      <div className="spread">
        <h2>Discussion</h2>
        <div className="row">
          <button type="button" className="btn btn-sm" onClick={() => react("like")}>Like{counts ? ` (${counts.likes})` : ""}</button>
          <button type="button" className="btn btn-sm" onClick={() => react("dislike")}>Dislike{counts ? ` (${counts.dislikes})` : ""}</button>
        </div>
      </div>
      {err && <p role="alert" className="alert alert-error">{err}</p>}
      {(list.data ?? []).length === 0 ? <p className="small muted">No comments yet.</p> : (
        <ul className="stack" style={{ listStyle: "none", padding: 0 }}>
          {list.data!.map((c) => (
            <li key={c.id} className="stack">
              <div className="spread small"><strong>{c.author}</strong><span className="muted">{c.created_at ? timeAgo(c.created_at) : ""}</span></div>
              <p>{c.text}</p>
              <div className="row">
                {c.mine && <button type="button" className="btn btn-sm btn-ghost" onClick={async () => { await surveys.removeComment(c.id); list.reload(); }}>Delete</button>}
                {!c.mine && <button type="button" className="btn btn-sm btn-ghost" onClick={async () => { await surveys.reportComment(c.id, "comment"); setErr(null); }}>Report</button>}
              </div>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={add} className="stack" aria-label="Add a comment">
        <div className="field"><label htmlFor="sv-comment">Comment</label><textarea id="sv-comment" name="text" maxLength={2000} rows={2} /></div>
        <p className="small muted">Comments show your pen name. On a survey aimed at a field, that hints at your interests.</p>
        <div><button className="btn btn-sm">Post comment</button></div>
      </form>
    </section>
  );
}

/** Answer one survey. Opening this page starts the server's anti-bot timer (GET /take). */
export function TakeSurvey({ survey }: { survey: PublicSurvey }) {
  const [vals, setVals] = useState<Record<string, AnswerValue | undefined>>({});
  const [consent, setConsent] = useState(false);
  const [done, setDone] = useState<{ until: string | null } | null>(null);
  const [withdrawn, setWithdrawn] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const answers: Record<string, AnswerValue> = {};
    for (const [k, v] of Object.entries(vals)) if (v !== undefined && v !== "" && !(Array.isArray(v) && !v.length)) answers[k] = v;
    const missing = survey.questions.filter((q) => q.required && !(q.id in answers));
    if (missing.length) { setErr(`Please answer: ${missing.map((q) => q.text).join("; ")}`); return; }
    setBusy(true);
    setErr(null);
    try {
      const r = await surveys.answer(survey.id, consent, answers);
      setDone({ until: r.can_withdraw_until });
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not send your answers");
    } finally {
      setBusy(false);
    }
  }

  if (withdrawn) return <EmptyState k="answer" text="Your answers were withdrawn and deleted." />;
  if (done) {
    return (
      <div className="stack">
        <section className="card stack" aria-label="Thank you">
          <h2>Thank you. Your answers were recorded anonymously.</h2>
          <p className="small muted">{done.until ? `You can withdraw them until ${new Date(done.until).toLocaleDateString()}.` : "You can withdraw them while the survey is open."}</p>
          <div><button type="button" className="btn btn-sm btn-danger" onClick={async () => {
            try { await surveys.withdraw(survey.id); setWithdrawn(true); } catch (x) { setErr(x instanceof Error ? x.message : "Could not withdraw"); }
          }}>Withdraw my answers</button></div>
          {err && <p role="alert" className="alert alert-error">{err}</p>}
        </section>
        <Discussion id={survey.id} />
      </div>
    );
  }
  return (
    <div className="stack">
      <form className="stack" onSubmit={submit} aria-label="Answer survey">
        <p className="notice" role="note">{survey.privacy}</p>
        {survey.raw_export && <p className="notice" role="note">The team may download anonymous answer rows (no name, account or time) after it closes.</p>}
        {survey.questions.map((q, i) => (
          <fieldset key={q.id} className="card stack">
            <legend id={`ans-${q.id}-l`}>{i + 1}. {q.text}{q.required ? "" : " (optional)"}</legend>
            <Input q={q} value={vals[q.id]} onChange={(v) => setVals({ ...vals, [q.id]: v })} />
          </fieldset>
        ))}
        {survey.audience === "agora" && (
          <section className="card stack" aria-label="Consent">
            <h2>Consent</h2>
            <p style={{ whiteSpace: "pre-wrap" }}>{survey.consent_text}</p>
            {survey.ethics?.approved && <p className="small muted">Ethics approval: {survey.ethics.board}, protocol {survey.ethics.protocol_id}{survey.ethics.institution ? `, ${survey.ethics.institution}` : ""}.</p>}
            <p className="small muted">Answers are erased {survey.retention_days} days after the survey closes.</p>
            <label className="check"><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> I have read this and agree to take part</label>
          </section>
        )}
        {err && <p role="alert" className="alert alert-error">{err}</p>}
        <div className="row">
          <button className="btn btn-primary" disabled={busy || (survey.audience === "agora" && !consent)}>{busy ? "Sending…" : "Send answers"}</button>
          <AskButton label="Report" className="btn-sm btn-ghost" required prompt="What is wrong with this survey?" submitLabel="Send report"
            onSubmit={async (reason) => { await surveys.report(survey.id, reason); setErr(null); }} />
        </div>
      </form>
      <Discussion id={survey.id} />
    </div>
  );
}
