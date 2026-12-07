"use client";
import { useEffect, useState, type FormEvent } from "react";
import { frontdesk, type AskResult } from "@/lib/api/frontdesk";

type Pending = { id: string; token?: string };
const key = (slug: string) => `agora.desk.${slug}`;

/** Ask a public desk. Escalated questions (no answer yet) keep their id and asker token so the visitor can check back. */
export function AskDesk({ slug, aiLabel }: { slug: string; aiLabel?: string }) {
  const [result, setResult] = useState<AskResult | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(key(slug));
      // eslint-disable-next-line react-hooks/set-state-in-effect -- reading browser storage once on mount
      if (saved) setPending(JSON.parse(saved) as Pending);
    } catch { /* storage unavailable */ }
  }, [slug]);

  function show(out: AskResult) {
    setResult(out);
    const p = out.answered ? null : { id: out.question_id, token: out.asker_token ?? pending?.token };
    setPending(p);
    try {
      if (p) sessionStorage.setItem(key(slug), JSON.stringify(p));
      else sessionStorage.removeItem(key(slug));
    } catch { /* storage unavailable */ }
  }
  async function ask(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const text = String(new FormData(e.currentTarget).get("q") ?? "");
    setErr(null);
    try {
      show(await frontdesk.ask(slug, text));
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not send");
    }
  }
  async function check() {
    if (!pending) return;
    setErr(null);
    try {
      show(await frontdesk.poll(slug, pending.id, pending.token));
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Could not check");
    }
  }
  return (
    <form className="card stack" onSubmit={ask} aria-label="Ask the desk">
      <h2>Ask the desk</h2>
      <div className="field"><label htmlFor="desk-q">Your question</label><textarea id="desk-q" name="q" required maxLength={2000} /></div>
      {aiLabel && <p className="small"><span className="tag tag-ai">AI</span> {aiLabel}</p>}
      <button className="btn btn-primary">Ask</button>
      {result && (
        <div role="status" className="stack">
          {result.answered
            ? <><p>{result.answer}</p>{result.label && <span className={`tag${result.answered_by === "desk" ? " tag-ai" : ""}`}>{result.label}</span>}</>
            : <p>{result.message || "Thanks: your question was sent to the desk."}</p>}
        </div>
      )}
      {pending && !result?.answered && (
        <button type="button" className="btn btn-sm" onClick={check}>Check for an answer</button>
      )}
      {err && <p role="alert" className="alert alert-error">{err}</p>}
    </form>
  );
}
