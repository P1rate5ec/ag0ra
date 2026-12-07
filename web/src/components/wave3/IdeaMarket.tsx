"use client";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { DEFAULT_TERMS, ideaMarket, type Idea, type IdeaMatch, type PriorArtResult } from "@/lib/api/wave3";
import { getSession } from "@/lib/auth/session";
import { useApi } from "@/lib/useApi";
import { ApiProblem } from "./NotEnabled";
import { EmptyState, StatusTag } from "@/components/ui";

const msg = (e: unknown) => (e instanceof Error ? e.message : "Something went wrong");

export function LegalNotice() {
  return <p className="notice" role="note">Ideas alone are not legally protectable. This is not legal advice.</p>;
}

export function ScoreSummary({ scores }: { scores?: Idea["scores"] }) {
  if (!scores || !scores.count) return <p className="muted">Not scored yet.</p>;
  const f = (n?: number | null) => (n === null || n === undefined ? "–" : String(n));
  return (
    <>
      <dl className="row" aria-label="Scores">
        {(["novelty", "specificity", "feasibility", "overall"] as const).map((k) => (
          <div key={k}><dt className="muted">{k}</dt><dd>{f(scores[k])}</dd></div>))}
      </dl>
      <p className="muted">From {scores.count} expert score{scores.count === 1 ? "" : "s"} (1 to 5).</p>
    </>
  );
}

export function IdeaForm({ onDone }: { onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(ev: FormEvent<HTMLFormElement>) {
    ev.preventDefault();
    const f = ev.currentTarget;
    const fd = new FormData(f);
    const s = (k: string) => String(fd.get(k) ?? "").trim();
    setBusy(true); setErr(null);
    try {
      await ideaMarket.create({
        title: s("title"), teaser: s("teaser"), full_text: s("full_text"),
        fields: s("fields").split(",").map((x) => x.trim()).filter(Boolean),
      });
      f.reset(); onDone();
    } catch (e) { setErr(msg(e)); } finally { setBusy(false); }
  }
  return (
    <form className="card stack" onSubmit={submit} aria-label="Post an idea">
      <h2>Post an idea</h2>
      <p className="notice" role="note">
        The full text stays sealed. Others see only the title and teaser until both of you sign the Idea Agreement.
      </p>
      <div className="field"><label htmlFor="id-title">Title</label><input id="id-title" name="title" required /></div>
      <div className="field"><label htmlFor="id-teaser">Teaser (public)</label><textarea id="id-teaser" name="teaser" rows={2} required /></div>
      <div className="field"><label htmlFor="id-full">Full idea (sealed)</label><textarea id="id-full" name="full_text" rows={5} required /></div>
      <div className="field"><label htmlFor="id-fields">Fields (comma separated)</label><input id="id-fields" name="fields" /></div>
      <p>Default terms: you receive {DEFAULT_TERMS.revenue_share_pct}% of net revenue for {DEFAULT_TERMS.years} years, or an agreed credit. There is no equity option.</p>
      <LegalNotice />
      {err && <ApiProblem error={err} what="The Idea Market" />}
      <div><button className="btn btn-primary" type="submit" disabled={busy}>{busy ? "Posting…" : "Post idea"}</button></div>
    </form>
  );
}

export function IdeaBrowse() {
  const [field, setField] = useState("");
  const [mine, setMine] = useState(false);
  const state = useApi(() => ideaMarket.list({ field: field.trim() || undefined, mine }), [field, mine]);
  return (
    <div className="stack">
      <IdeaForm onDone={state.reload} />
      <section aria-labelledby="ideas-h">
        <h2 id="ideas-h">Ideas</h2>
        <div className="row">
          <div className="field"><label htmlFor="ideas-field">Filter by field</label><input id="ideas-field" value={field} onChange={(e) => setField(e.target.value)} /></div>
          <label><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> My ideas</label>
        </div>
        {state.error ? <ApiProblem error={state.error} what="The Idea Market" />
          : state.loading || !state.data ? <p className="muted" aria-live="polite">Loading…</p>
          : state.data.items.length === 0 ? <EmptyState k="market" text="No ideas yet." />
          : <ul className="stack" style={{ listStyle: "none", padding: 0 }}>
            {state.data.items.map((i) => (
              <li key={i.id} className="card">
                <Link href={`/idea-market/${encodeURIComponent(i.id)}`}><strong>{i.title}</strong></Link>
                <p>{i.teaser}</p>
                {i.fields.map((f) => <span key={f} className="tag">{f}</span>)} <StatusTag status={i.status} />
              </li>))}
          </ul>}
      </section>
    </div>
  );
}

export function MatchRow({ m: initial, onChange }: { m: IdeaMatch; onChange: () => void }) {
  const [m, setM] = useState(initial);
  const [err, setErr] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [showAgreement, setShowAgreement] = useState(false);
  const [existing, setExisting] = useState("");
  const owner = m.role === "owner";
  const signed = owner ? m.owner_signed : m.builder_signed;
  const run = (fn: () => Promise<IdeaMatch>) => () => {
    setErr(null);
    fn().then((n) => { setM(n); onChange(); }).catch((e) => setErr(msg(e)));
  };
  const toggleAgreement = () => {
    if (showAgreement) { setShowAgreement(false); return; }
    setErr(null);
    ideaMarket.match(m.id).then((n) => { setM(n); setShowAgreement(true); }).catch((e) => setErr(msg(e)));
  };
  const cents = Math.round(Number(amount) * 100);
  return (
    <li className="card stack">
      <p><StatusTag status={m.status} /> You are the {m.role}. {m.pitch}</p>
      {m.overlap_check && <p className="muted">Overlap check: {m.overlap_check}.</p>}
      {m.overlap != null && <pre className="card" style={{ whiteSpace: "pre-wrap" }} aria-label="Overlap check result">{typeof m.overlap === "string" ? m.overlap : JSON.stringify(m.overlap, null, 2)}</pre>}
      <p className="muted">Signed: originator {m.owner_signed ? "yes" : "no"}, builder {m.builder_signed ? "yes" : "no"}.</p>
      <div className="row">
        {m.status === "proposed" && owner && <>
          <button className="btn btn-sm" type="button" onClick={run(() => ideaMarket.accept(m.id))}>Accept</button>
          <button className="btn btn-sm" type="button" onClick={run(() => ideaMarket.decline(m.id))}>Decline</button>
        </>}
        {m.status === "accepted" && !signed &&
          <button className="btn btn-sm" type="button" onClick={run(() => ideaMarket.sign(m.id))}>Sign Idea Agreement</button>}
        <button className="btn btn-sm" type="button" onClick={toggleAgreement}>{showAgreement ? "Hide agreement" : "View agreement"}</button>
      </div>
      {showAgreement && <pre className="card" style={{ whiteSpace: "pre-wrap" }}>{m.agreement}</pre>}
      {m.status === "signed" && (m.deal_id ? <p>Deal card created: <span className="tag">{m.deal_id}</span></p> : (
        <form className="row" aria-label="Open deal" onSubmit={(e) => { e.preventDefault(); run(() => ideaMarket.deal(m.id, cents))(); }}>
          <div className="field"><label htmlFor={`amt-${m.id}`}>Deal amount (USD)</label>
            <input id={`amt-${m.id}`} type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} required /></div>
          <button className="btn btn-sm" type="submit" disabled={!(cents > 0)}>Open deal</button>
        </form>))}
      {!owner && m.overlap_check !== "done" && (
        <form className="stack" aria-label="Overlap check" onSubmit={(e) => { e.preventDefault(); run(() => ideaMarket.overlap(m.id, existing.trim()))(); }}>
          <div className="field"><label htmlFor={`ov-${m.id}`}>Your existing related work</label>
            <textarea id={`ov-${m.id}`} rows={3} value={existing} onChange={(e) => setExisting(e.target.value)} disabled={m.status !== "signed"} />
            <span className="hint">{m.status === "signed" ? "Used for this check only and not stored." : "Available once both sides have signed the Idea Agreement."}</span></div>
          <div><button className="btn btn-sm" type="submit" disabled={m.status !== "signed" || !existing.trim()}>Run overlap check</button></div>
        </form>)}
      {err && <ApiProblem error={err} what="Matching" />}
    </li>
  );
}

function ScoreForm({ id, onDone }: { id: string; onDone: () => void }) {
  const [v, setV] = useState({ novelty: 3, specificity: 3, feasibility: 3 });
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState(false);
  async function submit(ev: FormEvent) {
    ev.preventDefault(); setErr(null); setOk(false);
    try { await ideaMarket.score(id, { ...v, ...(note.trim() ? { note: note.trim() } : {}) }); setOk(true); onDone(); } catch (e) { setErr(msg(e)); }
  }
  return (
    <form className="card stack" onSubmit={(e) => void submit(e)} aria-label="Score this idea">
      <h2>Score this idea (experts)</h2>
      <p className="muted">You must be a human expert sharing one of the idea&apos;s fields. Re-submitting replaces your score.</p>
      {(["novelty", "specificity", "feasibility"] as const).map((k) => (
        <div className="field" key={k}><label htmlFor={`sc-${k}`}>{k} (1 to 5)</label>
          <select id={`sc-${k}`} value={v[k]} onChange={(e) => setV({ ...v, [k]: Number(e.target.value) })}>
            {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}</select></div>))}
      <div className="field"><label htmlFor="sc-note">Note (optional)</label><textarea id="sc-note" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></div>
      {err && <ApiProblem error={err} what="Scoring" />}
      {ok && <p role="status" className="notice">Score saved.</p>}
      <div><button className="btn btn-sm" type="submit">Submit score</button></div>
    </form>
  );
}

function PriorArtBox({ id, current, onDone }: { id: string; current?: Idea["prior_art"]; onDone: () => void }) {
  const [res, setRes] = useState<PriorArtResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const pa = res ?? current;
  return (
    <section className="card stack" aria-labelledby="pa-h">
      <h2 id="pa-h">Prior art</h2>
      <p className="muted">An automated similarity hint against other Agora teasers. It is not a prior-art or patentability search.</p>
      <div><button className="btn btn-sm" type="button" onClick={() => { setErr(null); ideaMarket.priorArt(id).then((r) => { setRes(r); onDone(); }).catch((e) => setErr(msg(e))); }}>Run prior-art check</button></div>
      {err && <ApiProblem error={err} what="Prior art" />}
      {pa && pa.novelty !== undefined && (
        <div>
          <p>Novelty {Math.round(pa.novelty * 100)}%{pa.checked_at ? `, checked ${new Date(pa.checked_at).toLocaleDateString()}` : ""}.</p>
          {pa.basis && <p className="muted">{pa.basis}</p>}
          {pa.similar?.length ? <ul>{pa.similar.map((x, i) => <li key={i}>{x.title} ({x.source}, similarity {x.score})</li>)}</ul> : <p className="muted">Nothing similar found.</p>}
        </div>)}
    </section>
  );
}

export function IdeaDetail({ id }: { id: string }) {
  const idea = useApi(() => ideaMarket.get(id), [id]);
  const matches = useApi(() => ideaMarket.matches(), [id]);
  const [pitch, setPitch] = useState("");
  const [existing, setExisting] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [wErr, setWErr] = useState<string | null>(null);
  if (idea.error) return <ApiProblem error={idea.error} what="This idea" />;
  if (idea.loading || !idea.data) return <p className="muted" aria-live="polite">Loading…</p>;
  const d = idea.data;
  const isOwner = !!d.owner_id && d.owner_id === getSession()?.userId;
  const mine = (matches.data?.items ?? []).filter((m) => m.idea_id === id);
  async function send(ev: FormEvent) {
    ev.preventDefault(); setErr(null);
    try { await ideaMarket.interest(id, pitch.trim(), existing.trim() || undefined); setPitch(""); setExisting(""); matches.reload(); } catch (e) { setErr(msg(e)); }
  }
  return (
    <div className="stack">
      <Link href="/idea-market">← All ideas</Link>
      <header><h1>{d.title}</h1><p>{d.teaser}</p>{d.fields.map((f) => <span key={f} className="tag">{f}</span>)} <StatusTag status={d.status} /></header>
      <section className="card" aria-labelledby="sc-h"><h2 id="sc-h">Scores</h2><ScoreSummary scores={d.scores} /></section>
      <section className="card" aria-labelledby="ft-h">
        <h2 id="ft-h">Full idea</h2>
        {d.full_text_visible && d.full_text ? <p>{d.full_text}</p> : <p className="muted">Sealed until both sides sign the Idea Agreement.</p>}
        <p>Terms: {d.terms?.revenue_share_pct ?? DEFAULT_TERMS.revenue_share_pct}% of net revenue for {d.terms?.years ?? DEFAULT_TERMS.years} years{d.terms?.cap_minor ? `, capped at ${(d.terms.cap_minor / 100).toFixed(2)}` : ""}{d.terms?.credit === false ? "" : ", with credit"}.</p>
      </section>
      <LegalNotice />
      {isOwner ? (
        <>
          <PriorArtBox id={id} current={d.prior_art} onDone={idea.reload} />
          {d.status !== "withdrawn" && (
            <div>
              <button className="btn btn-sm" type="button" onClick={() => { setWErr(null); ideaMarket.withdraw(id).then(() => idea.reload()).catch((e) => setWErr(msg(e))); }}>Withdraw this idea</button>
              {wErr && <ApiProblem error={wErr} what="The Idea Market" />}
            </div>)}
        </>
      ) : (
        <>
          <ScoreForm id={id} onDone={idea.reload} />
          <form className="card stack" onSubmit={(e) => void send(e)} aria-label="I can build this">
            <div className="field"><label htmlFor="ib-pitch">I can build this: your pitch</label><textarea id="ib-pitch" rows={3} value={pitch} onChange={(e) => setPitch(e.target.value)} required /></div>
            <div className="field"><label htmlFor="ib-existing">Existing work (optional)</label>
              <textarea id="ib-existing" rows={3} value={existing} onChange={(e) => setExisting(e.target.value)} />
              <p className="muted">If you already have related work, describe it here. The Forgetful Referee overlap check runs only after both sides have signed the Idea Agreement, so nothing entered here is checked against the sealed idea yet.</p></div>
            {err && <ApiProblem error={err} what="The Idea Market" />}
            <div><button className="btn btn-primary" type="submit" disabled={!pitch.trim()}>I can build this</button></div>
          </form>
        </>)}
      <section aria-labelledby="mt-h">
        <h2 id="mt-h">Matches</h2>
        {matches.error ? <ApiProblem error={matches.error} what="Matching" />
          : mine.length === 0 ? <EmptyState text="No matches yet." />
          : <ul className="stack" style={{ listStyle: "none", padding: 0 }}>{mine.map((m) => <MatchRow key={m.id} m={m} onChange={matches.reload} />)}</ul>}
      </section>
    </div>
  );
}
